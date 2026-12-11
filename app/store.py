"""Private SQLite storage and the field-goal counting rules."""

from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import json
import math
import shutil
import sqlite3
from uuid import uuid4


class NotFound(ValueError):
    pass


class RetryConflict(ValueError):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    duration REAL NOT NULL,
    is_fixture INTEGER NOT NULL,
    upload_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(id),
    time_seconds REAL NOT NULL,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    points INTEGER,
    tag TEXT,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    request_key TEXT,
    request_payload TEXT,
    UNIQUE(video_id, request_key)
);
CREATE INDEX IF NOT EXISTS shots_by_video ON shots(video_id, time_seconds, id);
CREATE TABLE IF NOT EXISTS bookmark_shot_state (
    shot_id TEXT PRIMARY KEY REFERENCES shots(id),
    revision INTEGER NOT NULL DEFAULT 0,
    pristine INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bookmark_receipts (
    key TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(id),
    shot_id TEXT NOT NULL REFERENCES shots(id),
    command TEXT NOT NULL,
    revision INTEGER NOT NULL,
    before_values TEXT,
    undo_of TEXT UNIQUE REFERENCES bookmark_receipts(key)
);
"""

EDITABLE = ("time_seconds", "kind", "outcome", "points", "tag", "status")
MANUAL_CREATION_UNDONE = """
shots.source = 'manual' AND shots.status = 'dismissed' AND EXISTS (
    SELECT 1 FROM bookmark_receipts AS receipt WHERE receipt.shot_id = shots.id
    AND receipt.before_values IS NULL AND receipt.undo_of IS NULL
)
"""


def _anchor(row):
    """Return authentic stored V3 coordinates, including on previously edited rows."""
    if row["source"] != "model" or not row["request_key"] or not row["request_key"].startswith("v3:"):
        return None
    try:
        payload = json.loads(row["request_payload"])
        review, evidence = payload["review"], payload["evidence"]
        if (type(review) not in (int, float) or type(evidence) not in (int, float)
                or not 0 <= review <= evidence or not math.isfinite(evidence)
                or row["request_key"] != f"v3:{review:.3f}:{evidence:.3f}"):
            return None
        return review, evidence
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _matchable(row, anchor, duration):
    return (anchor is not None and anchor[1] <= duration and row["pristine"] == 1
            and row["time_seconds"] == anchor[0] and row["kind"] == "field_goal"
            and row["outcome"] == "unknown" and row["status"] == "candidate"
            and row["points"] is None and row["tag"] is None)


def _near_bookmark(bookmark, seconds):
    return abs(bookmark - Decimal(str(seconds))) <= 1


def _counts(shots):
    made = sum(shot["outcome"] == "made" for shot in shots)
    missed = sum(shot["outcome"] == "missed" for shot in shots)
    resolved = made + missed
    return {
        "attempts": len(shots), "made": made, "missed": missed,
        "resolved": resolved, "pending": len(shots) - resolved,
        "fg_pct": 100 * made / resolved if resolved else None,
    }


def summarize(shots):
    confirmed = [shot for shot in shots if shot["status"] == "confirmed"]
    goals = [shot for shot in confirmed if shot["kind"] == "field_goal"]
    return {
        **_counts(goals),
        "twos": _counts([shot for shot in goals if shot["points"] == 2]),
        "threes": _counts([shot for shot in goals if shot["points"] == 3]),
        "unknown": _counts([shot for shot in goals if shot["points"] is None]),
        "free_throws": _counts([shot for shot in confirmed if shot["kind"] == "free_throw"]),
    }


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.media = root / "media"
        self.media.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.root / "review.sqlite3")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def _video(row):
        if row is None:
            raise NotFound("Video not found")
        return {
            "id": row["id"], "title": row["title"], "duration": row["duration"],
            "is_fixture": bool(row["is_fixture"]), "url": f"/api/videos/{row['id']}/media",
        }

    @staticmethod
    def _get_video(db, video_id):
        return Store._video(db.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone())

    @staticmethod
    def _shot_rows(db, video_id):
        # Undo retains the manual request receipt without leaving a visible or matchable shot.
        return db.execute(
            f"""SELECT shots.*, state.revision, state.pristine FROM shots
               LEFT JOIN bookmark_shot_state AS state ON state.shot_id = shots.id
               WHERE video_id = ? AND NOT ({MANUAL_CREATION_UNDONE}) ORDER BY time_seconds, id""", (video_id,),
        ).fetchall()

    @staticmethod
    def _get_shot(db, video_id, shot_id):
        row = db.execute(
            f"""SELECT shots.*, state.revision, state.pristine, ({MANUAL_CREATION_UNDONE}) AS creation_undone FROM shots
               LEFT JOIN bookmark_shot_state AS state ON state.shot_id = shots.id
               WHERE video_id = ? AND id = ?""", (video_id, shot_id),
        ).fetchone()
        if row is None:
            raise NotFound("Shot not found")
        return row

    @staticmethod
    def _get_shots(db, video_id, duration):
        shots = []
        for row in Store._shot_rows(db, video_id):
            shot = {field: row[field] for field in ("id", *EDITABLE, "source")}
            if row["source"] == "model":
                anchor = _anchor(row)
                shot["bookmark_matchable"] = _matchable(row, anchor, duration)
                if anchor is not None:
                    shot["bookmark_anchor_time"] = anchor[0]
                    if anchor[1] <= duration:
                        shot["evidence_time_seconds"] = anchor[1]
                if row["revision"] is not None:
                    shot["bookmark_revision"] = row["revision"]
            shots.append(shot)
        return shots

    @staticmethod
    def _view(db, video_id):
        video = Store._get_video(db, video_id)
        shots = Store._get_shots(db, video_id, video["duration"])
        return {"video": video, "shots": shots, "stats": summarize(shots)}

    def view(self, video_id):
        with self.connect() as db:
            db.execute("BEGIN")
            return self._view(db, video_id)

    def videos(self):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM videos ORDER BY is_fixture, rowid DESC")
            return [self._video(row) for row in rows]

    def media_path(self, video_id):
        with self.connect() as db:
            self._get_video(db, video_id)
        return self.media / f"{video_id}.mp4"

    def by_upload_key(self, key):
        if key is None:
            return None
        with self.connect() as db:
            row = db.execute("SELECT id FROM videos WHERE upload_key = ?", (key,)).fetchone()
            return self._view(db, row["id"]) if row else None

    def install_video(self, video_id, title, duration, prepared_media, *, upload_key=None):
        target = self.media / f"{video_id}.mp4"
        with self.connect(write=True) as db:
            if upload_key:
                row = db.execute("SELECT id FROM videos WHERE upload_key = ?", (upload_key,)).fetchone()
                if row:
                    return self._view(db, row["id"])
            prepared_media.replace(target)
            try:
                db.execute("INSERT INTO videos VALUES (?, ?, ?, 0, ?)",
                           (video_id, title, duration, upload_key))
                return self._view(db, video_id)
            except Exception:
                target.unlink(missing_ok=True)
                raise

    @staticmethod
    def _insert_shot(db, video_id, values, source, request_key=None, request_payload=None):
        shot_id = uuid4().hex
        db.execute(
            """INSERT INTO shots (video_id, id, time_seconds, kind, outcome, points, tag, status,
                                  source, request_key, request_payload)
               VALUES (:video_id, :id, :time_seconds, :kind, :outcome, :points, :tag, :status,
                       :source, :request_key, :request_payload)""",
            {**values, "id": shot_id, "video_id": video_id, "source": source,
             "request_key": request_key, "request_payload": request_payload},
        )
        return shot_id

    def add_shot(self, video_id, values, request_key, request_payload):
        request_key = f"manual:{request_key}" if request_key else None
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            if request_key:
                row = db.execute(
                    "SELECT id, request_payload FROM shots WHERE video_id = ? AND request_key = ?",
                    (video_id, request_key),
                ).fetchone()
                if row:
                    if row["request_payload"] != request_payload:
                        raise RetryConflict("This retry key was already used for a different shot")
                    return {**self._view(db, video_id), "saved_shot_id": row["id"]}
            if values["time_seconds"] > video["duration"]:
                raise ValueError("Shot time is outside the video")
            shot_id = self._insert_shot(db, video_id, values, "manual", request_key, request_payload)
            if request_key:
                db.execute("INSERT INTO bookmark_shot_state (shot_id) VALUES (?)", (shot_id,))
            return {**self._view(db, video_id), "saved_shot_id": shot_id}

    def add_proposals(self, video_id, proposals):
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            for request_key, values in proposals:
                if values["time_seconds"] > video["duration"]:
                    raise ValueError("Proposal time is outside the video")
                exists = db.execute("SELECT 1 FROM shots WHERE video_id = ? AND request_key = ?",
                                    (video_id, request_key)).fetchone()
                if not exists:
                    self._insert_shot(db, video_id, values, "model", request_key)
            return self._view(db, video_id)

    def add_v3_cues(self, video_id, cues):
        """Keep original model anchors across edits, rejections and repeat runs."""
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            rows = db.execute(
                "SELECT time_seconds, request_payload FROM shots WHERE video_id = ? AND source = 'model'", (video_id,)
            )
            anchors = []
            for row in rows:
                payload = json.loads(row["request_payload"]) if row["request_payload"] else {}
                anchors.append((payload.get("review", row["time_seconds"]), payload.get("evidence")))
            added = 0
            for review, evidence in dict.fromkeys(cues):
                if evidence > video["duration"]:
                    raise ValueError("V3 cue is outside the video")
                # Only compare earlier passes. Distinct cues in this pass stay available to review.
                if any(abs(review - old_review) <= .25 and
                       (old_evidence is None or abs(evidence - old_evidence) <= .25)
                       for old_review, old_evidence in anchors):
                    continue
                payload = json.dumps({"review": review, "evidence": evidence})
                fields = {"time_seconds": review, "kind": "field_goal", "outcome": "unknown",
                          "points": None, "tag": None, "status": "candidate"}
                shot_id = self._insert_shot(db, video_id, fields, "model", f"v3:{review:.3f}:{evidence:.3f}", payload)
                db.execute("INSERT INTO bookmark_shot_state (shot_id) VALUES (?)", (shot_id,))
                added += 1
            return self._view(db, video_id), added

    @staticmethod
    def _write_shot(db, existing, update, duration):
        values = {**dict(existing), **update}
        if values["kind"] == "free_throw":
            values["points"] = None
        if not 0 <= values["time_seconds"] <= duration:
            raise ValueError("Shot time is outside the video")
        db.execute(
            """UPDATE shots SET time_seconds=:time_seconds, kind=:kind, outcome=:outcome,
                                points=:points, tag=:tag, status=:status
               WHERE id=:id AND video_id=:video_id""", values,
        )

    @staticmethod
    def _receipt_retried(db, video_id, shot_id, key, command):
        row = db.execute("SELECT * FROM bookmark_receipts WHERE key = ?", (key,)).fetchone()
        if row is None:
            return False
        if (row["video_id"], row["shot_id"], row["command"]) != (video_id, shot_id, command):
            raise RetryConflict("This retry key was already used for a different bookmark edit")
        return True

    @staticmethod
    def _advance_bookmark_revision(db, shot_id, *, pristine=False):
        db.execute("UPDATE bookmark_shot_state SET revision = revision + 1, pristine = ? WHERE shot_id = ?",
                   (pristine, shot_id))

    def edit_shot(self, video_id, shot_id, update):
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            existing = self._get_shot(db, video_id, shot_id)
            if existing["creation_undone"]:
                raise RetryConflict("This observed attempt has already been undone")
            self._write_shot(db, existing, update, video["duration"])
            if update:
                self._advance_bookmark_revision(db, shot_id)
            return self._view(db, video_id)

    @staticmethod
    def _check_bookmark_neighbors(rows, shot_id, bookmark, explicit_selection):
        for row in rows:
            if row["id"] == shot_id:
                continue
            if explicit_selection:
                if row["status"] == "confirmed" and abs(bookmark - Decimal(str(row["time_seconds"]))) <= Decimal("0.001"):
                    raise RetryConflict("A shot is already confirmed at this observed frame")
                continue
            other_anchor = _anchor(row)
            if (_near_bookmark(bookmark, row["time_seconds"])
                    or (other_anchor is not None and _near_bookmark(bookmark, other_anchor[0]))):
                raise RetryConflict("Another shot is near this release. Review the nearby shots first")

    def resolve_bookmark(self, video_id, shot_id, update, key, expected_time, expected_revision,
                         *, explicit_selection=False):
        edit = {"edit": update, "cue_time": str(expected_time), "revision": expected_revision}
        if explicit_selection:
            edit["explicit_selection"] = True
        command = json.dumps(edit, sort_keys=True)
        dismisses_cue = explicit_selection and update == {"status": "dismissed"}
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            existing = self._get_shot(db, video_id, shot_id)
            if self._receipt_retried(db, video_id, shot_id, key, command):
                return self._view(db, video_id)
            if not dismisses_cue and (not {"time_seconds", "kind", "status", "outcome"} <= update.keys() or (
                    update["status"] != "confirmed" or update["outcome"] not in {"made", "missed"})):
                raise ValueError("Supply the release time, shot type and a confirmed made or missed outcome")
            anchor = _anchor(existing)
            if (not _matchable(existing, anchor, video["duration"]) or existing["revision"] != expected_revision
                    or Decimal(str(anchor[0])) != expected_time):
                raise RetryConflict("This suggestion changed. Review it again before saving the release")
            if not dismisses_cue:
                bookmark = Decimal(str(update["time_seconds"]))
                if not _near_bookmark(bookmark, anchor[0]):
                    raise ValueError("The release must be within one second of the original suggestion")
                self._check_bookmark_neighbors(self._shot_rows(db, video_id), shot_id, bookmark, explicit_selection)
            before = json.dumps({field: existing[field] for field in EDITABLE})
            self._write_shot(db, existing, update, video["duration"])
            self._advance_bookmark_revision(db, shot_id)
            db.execute("""INSERT INTO bookmark_receipts (key, video_id, shot_id, command, revision, before_values)
                          VALUES (?, ?, ?, ?, ?, ?)""",
                       (key, video_id, shot_id, command, existing["revision"] + 1, before))
            return self._view(db, video_id)

    def undo_bookmark(self, video_id, shot_id, key, resolve_key):
        command = json.dumps({"undo": resolve_key})
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            existing = self._get_shot(db, video_id, shot_id)
            if self._receipt_retried(db, video_id, shot_id, key, command):
                return self._view(db, video_id)
            original = db.execute(
                """SELECT revision, before_values FROM bookmark_receipts
                   WHERE key = ? AND video_id = ? AND shot_id = ? AND before_values IS NOT NULL""",
                (resolve_key, video_id, shot_id),
            ).fetchone()
            already_undone = db.execute("SELECT 1 FROM bookmark_receipts WHERE undo_of = ?", (resolve_key,)).fetchone()
            if original is None or already_undone or existing["revision"] != original["revision"]:
                raise RetryConflict("This release cannot be undone because the shot has already changed")
            self._write_shot(db, existing, json.loads(original["before_values"]), video["duration"])
            self._advance_bookmark_revision(db, shot_id, pristine=True)
            db.execute("""INSERT INTO bookmark_receipts (key, video_id, shot_id, command, revision, undo_of)
                          VALUES (?, ?, ?, ?, ?, ?)""",
                       (key, video_id, shot_id, command, existing["revision"] + 1, resolve_key))
            return self._view(db, video_id)

    def undo_creation(self, video_id, shot_id, key, creation_key):
        """Dismiss one untouched manual addition and keep its original retry receipt."""
        command = json.dumps({"undo_creation": creation_key})
        with self.connect(write=True) as db:
            video = self._get_video(db, video_id)
            existing = self._get_shot(db, video_id, shot_id)
            if self._receipt_retried(db, video_id, shot_id, key, command):
                return self._view(db, video_id)
            if (existing["source"] != "manual" or existing["request_key"] != f"manual:{creation_key}"
                    or existing["revision"] != 0 or existing["status"] != "confirmed"
                    or existing["outcome"] not in {"made", "missed"}):
                raise RetryConflict("This observed attempt cannot be undone because the shot has already changed")
            self._write_shot(db, existing, {"status": "dismissed"}, video["duration"])
            self._advance_bookmark_revision(db, shot_id)
            db.execute("""INSERT INTO bookmark_receipts (key, video_id, shot_id, command, revision)
                          VALUES (?, ?, ?, ?, ?)""", (key, video_id, shot_id, command, existing["revision"] + 1))
            return self._view(db, video_id)


def install_fixture(root, video_id, title, duration, media, shots):
    store = Store(root)
    with store.connect(write=True) as db:
        if db.execute("SELECT 1 FROM videos WHERE id = ?", (video_id,)).fetchone():
            return store._view(db, video_id)
        target = store.media / f"{video_id}.mp4"
        temp = target.with_suffix(".mp4.partial")
        shutil.copyfile(media, temp)
        temp.replace(target)
        try:
            db.execute("INSERT INTO videos VALUES (?, ?, ?, 1, NULL)", (video_id, title, duration))
            for shot in shots:
                if not 0 <= shot["time_seconds"] <= duration:
                    raise ValueError("Fixture release time outside video")
                store._insert_shot(db, video_id, {"tag": None, **shot}, "fixture")
            return store._view(db, video_id)
        except Exception:
            target.unlink(missing_ok=True)
            raise
