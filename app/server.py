"""Loopback-only review server. All media and database records stay on disk."""

from contextlib import asynccontextmanager
import csv
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
import json
import math
import os
import re
import shutil
import subprocess
from time import perf_counter
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .assisted import SuggestionError, import_v3, run_v3
from .evidence import (
    EvidenceBusy, EvidenceUnreadable, MAX_FRAMES, MAX_QUEUE_CARDS, MAX_QUEUE_GAP,
    MAX_RELEASE_RADIUS, MAX_SPAN, render_queue_evidence, render_release_evidence, render_strip,
)
from .store import NotFound, RetryConflict, Store

PROJECT = Path(__file__).resolve().parents[1]
STATIC = PROJECT / "app" / "static"
Kind = Literal["field_goal", "free_throw"]
Outcome = Literal["made", "missed", "unknown"]
Points = Literal[2, 3]
Tag = Literal["layup", "dunk", "jump", "other"]
Status = Literal["confirmed", "candidate", "dismissed"]
Time = Annotated[FiniteFloat, Field(ge=0)]
RetryKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=100)]
ExpectedCueTime = Annotated[str | None, Header(alias="X-Expected-Cue-Time", max_length=51)]
ExpectedCueRevision = Annotated[str | None, Header(alias="X-Expected-Cue-Revision", max_length=19)]
ExplicitCueSelection = Annotated[Literal["1"] | None, Header(alias="X-Explicit-Cue-Selection")]
UndoBookmarkKey = Annotated[str | None, Header(alias="X-Undo-Bookmark-Key", max_length=36)]
UndoCreationKey = Annotated[str | None, Header(alias="X-Undo-Creation-Key", max_length=36)]
RimCoordinate = Annotated[FiniteFloat, Field(gt=0, lt=1)]
CropCoordinate = Annotated[FiniteFloat | None, Query(ge=0, le=1)]


class SuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rim: tuple[RimCoordinate, RimCoordinate]


class QueueEvidenceCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Annotated[str, Field(min_length=1, max_length=120)]
    release: Time
    evidence: Time | None = None


class QueueEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cards: Annotated[list[QueueEvidenceCard], Field(min_length=1, max_length=MAX_QUEUE_CARDS)]
    x: Annotated[FiniteFloat | None, Field(ge=0, le=1)] = None
    y: Annotated[FiniteFloat | None, Field(ge=0, le=1)] = None

    @model_validator(mode="after")
    def validate_card_keys_and_crop(self):
        if len({card.key for card in self.cards}) != len(self.cards):
            raise ValueError("Each visible card needs a distinct key.")
        if (self.x is None) != (self.y is None):
            raise ValueError("Supply both crop coordinates, or leave both empty.")
        return self


class ShotFields(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Shot(ShotFields):
    time_seconds: Time
    kind: Kind = "field_goal"
    outcome: Outcome = "unknown"
    points: Points | None = None
    tag: Tag | None = None
    status: Status = "confirmed"


class ShotEdit(ShotFields):
    time_seconds: Time | None = None
    kind: Kind | None = None
    outcome: Outcome | None = None
    points: Points | None = None
    tag: Tag | None = None
    status: Status | None = None

    @model_validator(mode="after")
    def require_values(self):
        for field in self.model_fields_set - {"points", "tag"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty")
        return self


def _bookmark_key(value):
    try:
        normalized = str(UUID(value))
        if normalized == value.lower():
            return normalized
    except (AttributeError, TypeError, ValueError):
        pass
    raise ValueError("Bookmark edit keys must be UUIDs")


def _expected_bookmark(time, revision):
    if time is None or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,30})?", time):
        raise ValueError("Supply the original suggestion time as nonnegative seconds")
    if revision is None or not re.fullmatch(r"[0-9]{1,19}", revision) or int(revision) >= 2**63:
        raise ValueError("Supply the original suggestion revision as a nonnegative integer")
    whole, _, fraction = time.partition(".")
    # Preserve exact decimal value without rounding an unusually precise header.
    exact = f"{int(whole)}.{fraction.rstrip('0')}" if fraction.rstrip("0") else str(int(whole))
    return Decimal(exact), int(revision)


def _codec_command(*args):
    try:
        return subprocess.run(args, capture_output=True, check=True, text=True)
    except FileNotFoundError as exc:
        raise HTTPException(503, "Install ffmpeg and ffprobe to import video") from exc
    except subprocess.CalledProcessError as exc:
        raise HTTPException(422, "This file could not be read as video") from exc


def probe_duration(video):
    result = _codec_command("ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=codec_name:format=duration", "-of", "json", str(video))
    try:
        info = json.loads(result.stdout)
        if not info["streams"]:
            raise ValueError("no video stream")
        duration = float(info["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("no playable duration")
        return duration
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, "This file has no playable video duration") from exc


def prepare_video(source, target):
    probe_duration(source)
    _codec_command(
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-movflags", "+faststart", str(target),
    )
    return probe_duration(target)


def _evidence_response(kind, renderer, *args):
    started = perf_counter()
    try:
        strip = renderer(*args)
    except EvidenceBusy as exc:
        raise HTTPException(503, str(exc)) from exc
    except EvidenceUnreadable as exc:
        raise HTTPException(422, str(exc)) from exc
    return JSONResponse(strip, headers={
        "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
        "Server-Timing": f"{kind};dur={(perf_counter() - started) * 1000:.2f}",
    })


def create_app(data_root=None):
    data_root = Path(data_root or os.environ.get("BASKETBALL_DATA_DIR") or PROJECT / "local-data")

    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(data_root)
        yield

    app = FastAPI(title="Basketball Stat Builder", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method in {"POST", "PATCH"} and origin:
            try:
                parsed = urlsplit(origin)
                allowed = parsed.scheme == request.url.scheme and parsed.netloc == request.headers["host"]
            except ValueError:
                allowed = False
            if not allowed:
                return JSONResponse({"detail": "Use the local review page to edit or import video"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(NotFound)
    async def missing(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(RetryConflict)
    async def retry_conflict(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/videos")
    def videos():
        return {"videos": app.state.store.videos()}

    @app.post("/api/videos", status_code=201)
    def upload(file: Annotated[UploadFile, File()], idempotency_key: RetryKey = None):
        store = app.state.store
        existing = store.by_upload_key(idempotency_key)
        if existing:
            return existing
        title = Path((file.filename or "Untitled clip").replace("\\", "/")).name[:240] or "Untitled clip"
        with TemporaryDirectory(prefix=".upload-", dir=store.root) as work:
            source = Path(work) / "input"
            target = Path(work) / "playback.mp4"
            with source.open("wb") as stream:
                shutil.copyfileobj(file.file, stream)
            duration = prepare_video(source, target)
            return store.install_video(uuid4().hex, title, duration, target, upload_key=idempotency_key)

    @app.get("/api/videos/{video_id}")
    def video(video_id: str):
        return app.state.store.view(video_id)

    @app.get("/api/videos/{video_id}/export.csv", response_class=Response)
    def export_shots(video_id: str):
        shots = app.state.store.view(video_id)["shots"]
        fields = ("time_seconds", "kind", "outcome", "points", "tag")
        document = StringIO(newline="")
        writer = csv.writer(document)
        writer.writerow(fields)
        for shot in shots:
            if shot["status"] != "confirmed":
                continue
            try:
                row = Shot.model_validate({field: shot[field] for field in fields}).model_dump()
            except ValidationError as exc:
                raise HTTPException(422, "A saved shot contains invalid export values") from exc
            writer.writerow(row[field] for field in fields)
        return Response(document.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": 'attachment; filename="basketball-shots.csv"',
            "Cache-Control": "no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
        })

    @app.post("/api/videos/{video_id}/suggestions")
    def suggestions(video_id: str, body: SuggestionRequest):
        store = app.state.store
        path = store.media_path(video_id)
        began = perf_counter()
        try:
            packet = run_v3(path, body.rim)
            computed = perf_counter()
            board, added = import_v3(store, video_id, path, packet)
        except SuggestionError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {**board, "suggestions": {"added": added, "proposed": len(packet["proposals"]),
                    "elapsed_seconds": perf_counter() - began, "compute_seconds": computed - began}}

    @app.get("/api/videos/{video_id}/media")
    def media(video_id: str):
        return FileResponse(app.state.store.media_path(video_id), media_type="video/mp4")

    @app.get("/api/videos/{video_id}/outcome-evidence")
    def outcome_evidence(video_id: str, t: Annotated[list[Time], Query(min_length=1, max_length=MAX_FRAMES)],
                         x: CropCoordinate = None, y: CropCoordinate = None):
        store = app.state.store
        duration = store.view(video_id)["video"]["duration"]
        if t != sorted(t) or t[-1] - t[0] > MAX_SPAN or t[-1] > duration + .05:
            raise HTTPException(422, "Supply ordered frame times within five seconds of the same clip.")
        if (x is None) != (y is None):
            raise HTTPException(422, "Supply both crop coordinates, or leave both empty.")
        return _evidence_response("outcome-evidence", render_strip, store.media_path(video_id), duration, t,
                                  .5 if x is None else x, .45 if y is None else y)

    @app.get("/api/videos/{video_id}/release-evidence")
    def release_evidence(video_id: str, t: Annotated[FiniteFloat, Query(ge=0)],
                         span: Annotated[FiniteFloat, Query(ge=0, le=MAX_RELEASE_RADIUS)] = .8):
        store = app.state.store
        duration = store.view(video_id)["video"]["duration"]
        if t > duration + .05:
            raise HTTPException(422, "Release evidence needs a time within this clip.")
        return _evidence_response("release-evidence", render_release_evidence, store.media_path(video_id),
                                  duration, min(t, duration), span)

    @app.post("/api/videos/{video_id}/queue-evidence")
    def queue_evidence(video_id: str, body: QueueEvidenceRequest):
        store = app.state.store
        duration = store.view(video_id)["video"]["duration"]
        cards = []
        for card in body.cards:
            if card.release > duration + .05 or (card.evidence is not None and (
                    card.evidence > duration + .05 or abs(card.evidence - card.release) > MAX_QUEUE_GAP)):
                raise HTTPException(422, "Queue frames must be within this clip and near their release.")
            outcome = None if card.evidence is None else min(card.evidence, duration)
            cards.append((card.key, min(card.release, duration), outcome))
        return _evidence_response("queue-evidence", render_queue_evidence, store.media_path(video_id),
                                  duration, cards, .5 if body.x is None else body.x,
                                  .45 if body.y is None else body.y)

    @app.post("/api/videos/{video_id}/shots", status_code=201)
    def add_shot(video_id: str, shot: Shot, idempotency_key: RetryKey = None):
        values = shot.model_dump()
        if shot.kind == "free_throw":
            values["points"] = None
        try:
            return app.state.store.add_shot(video_id, values, idempotency_key, json.dumps(values, sort_keys=True))
        except (NotFound, RetryConflict):
            raise
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.patch("/api/videos/{video_id}/shots/{shot_id}")
    def edit_shot(video_id: str, shot_id: str, edit: ShotEdit, idempotency_key: RetryKey = None,
                  expected_cue_time: ExpectedCueTime = None, expected_cue_revision: ExpectedCueRevision = None,
                  undo_bookmark_key: UndoBookmarkKey = None, undo_creation_key: UndoCreationKey = None,
                  explicit_cue_selection: ExplicitCueSelection = None):
        store = app.state.store
        update = edit.model_dump(exclude_unset=True)
        try:
            if all(control is None for control in (idempotency_key, expected_cue_time, expected_cue_revision,
                                                    undo_bookmark_key, undo_creation_key, explicit_cue_selection)):
                return store.edit_shot(video_id, shot_id, update)
            key = _bookmark_key(idempotency_key)
            if undo_creation_key is not None:
                if update or any(control is not None for control in (expected_cue_time, expected_cue_revision,
                                                                    undo_bookmark_key, explicit_cue_selection)):
                    raise ValueError("Observed-attempt Undo needs an empty body and the original creation key")
                return store.undo_creation(video_id, shot_id, key, _bookmark_key(undo_creation_key))
            if undo_bookmark_key is not None:
                if update or any(control is not None for control in (expected_cue_time, expected_cue_revision,
                                                                    explicit_cue_selection)):
                    raise ValueError("Bookmark Undo needs an empty body and the original resolve key")
                return store.undo_bookmark(video_id, shot_id, key, _bookmark_key(undo_bookmark_key))
            expected_time, expected_revision = _expected_bookmark(expected_cue_time, expected_cue_revision)
            return store.resolve_bookmark(video_id, shot_id, update, key, expected_time, expected_revision,
                                          explicit_selection=explicit_cue_selection is not None)
        except (NotFound, RetryConflict):
            raise
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    return app


app = create_app()
