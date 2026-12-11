import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app.server import create_app
from app.store import install_fixture, summarize

FIXTURE = [
    dict(time_seconds=1, kind="field_goal", outcome="made", points=2, tag="layup", status="confirmed"),
    dict(time_seconds=2, kind="field_goal", outcome="missed", points=3, tag="jump", status="confirmed"),
    dict(time_seconds=3, kind="field_goal", outcome="unknown", points=None, status="confirmed"),
    dict(time_seconds=4, kind="free_throw", outcome="made", points=None, status="confirmed"),
    dict(time_seconds=5, kind="field_goal", outcome="made", points=3, status="candidate"),
    dict(time_seconds=6, kind="field_goal", outcome="missed", points=2, status="dismissed"),
]


def box(stats):
    return tuple(stats[k] for k in ("attempts", "made", "missed", "pending", "resolved", "fg_pct"))


def test_confirmed_field_goals_and_the_resolved_denominator():
    stats = summarize(FIXTURE)
    assert box(stats) == (3, 1, 1, 1, 2, 50)
    assert box(stats["twos"]) == (1, 1, 0, 0, 1, 100)
    assert box(stats["threes"]) == (1, 0, 1, 0, 1, 0)
    assert box(stats["unknown"]) == (1, 0, 0, 1, 0, None)
    assert box(stats["free_throws"]) == (1, 1, 0, 0, 1, 100)
    assert box(summarize([])) == (0, 0, 0, 0, 0, None)


@pytest.fixture
def review(tmp_path):
    file_path = tmp_path / "fixture.mp4"
    file_path.write_bytes(b"fixture-media-for-range-test")
    install_fixture(tmp_path / "data", "fixture", "Review fixture", 12, file_path, FIXTURE)
    with TestClient(create_app(tmp_path / "data"), base_url="http://localhost") as client:
        yield client, tmp_path / "data"


def test_edit_review_reload_and_retry(review):
    client, data = review
    route = "/api/videos/fixture"
    response = client.get(route)
    assert response.status_code == 200
    view = response.json()
    assert view["video"]["is_fixture"] is True
    assert box(view["stats"]) == (3, 1, 1, 1, 2, 50)
    shots = {row["time_seconds"]: row for row in view["shots"]}

    def patch(t, values):
        response = client.patch(route + "/shots/" + shots[t]["id"], json=values)
        assert response.status_code == 200, response.text
        return response.json()

    view = patch(2, {"outcome": "made", "points": 2, "time_seconds": 2.25, "tag": "jump"})
    assert box(view["stats"]) == (3, 2, 0, 1, 2, 100)
    assert box(view["stats"]["twos"]) == (2, 2, 0, 0, 2, 100)
    view = patch(5, {"status": "confirmed", "outcome": "unknown", "points": None})
    assert box(view["stats"]) == (4, 2, 0, 2, 2, 100)
    view = patch(1, {"status": "dismissed"})
    assert box(view["stats"]) == (3, 1, 0, 2, 1, 100)
    new_shot = dict(time_seconds=7.5, outcome="missed", points=3, tag="jump")
    for _ in range(2):
        response = client.post(route + "/shots", json=new_shot,
                               headers={"Idempotency-Key": "retry-add-1"})
        assert response.status_code in (200, 201), response.text
    assert box(response.json()["stats"]) == (4, 1, 1, 2, 2, 50)
    manual = next(shot for shot in response.json()["shots"] if shot["time_seconds"] == 7.5)
    assert manual["source"] == "manual" and manual["status"] == "confirmed"
    retry = client.post(route + "/shots", json={**new_shot, "time_seconds": 8},
                        headers={"Idempotency-Key": "retry-add-1"})
    assert retry.status_code == 409
    corrected = client.patch(route + "/shots/" + manual["id"], json={"kind": "free_throw", "outcome": "made"})
    assert corrected.status_code == 200
    assert box(corrected.json()["stats"]) == (3, 1, 0, 2, 1, 100)
    assert box(corrected.json()["stats"]["free_throws"]) == (2, 2, 0, 0, 2, 100)
    with TestClient(create_app(data), base_url="http://localhost") as reopened:
        assert reopened.get(route).json() == corrected.json()
        assert reopened.get("/api/videos").json()["videos"][0]["id"] == "fixture"
        assert reopened.get(route + "/media", headers={"Range": "bytes=0-6"}).content == b"fixture"


def test_invalid_edits_leave_shots_unchanged(review):
    client, _ = review
    route = "/api/videos/fixture"
    original = client.get(route).json()
    id_ = original["shots"][0]["id"]
    for patch in ({"time_seconds": 99}, {"points": 1}, {"status": None}, {"source": "model"}):
        assert client.patch(f"{route}/shots/{id_}", json=patch).status_code == 422
    assert client.get(route).json() == original
    assert client.patch(f"{route}/shots/missing", json={"outcome": "made"}).status_code == 404


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg and ffprobe required")
def test_browser_compatible_upload_and_video_ranges(tmp_path):
    video = tmp_path / "phone.mov"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", "color=black:size=160x90:rate=12:duration=1", "-c:v", "mpeg4", str(video)], check=True)
    with TestClient(create_app(tmp_path / "data"), base_url="http://localhost") as client:
        payload = {"file": ("phone.mov", video.read_bytes(), "video/quicktime")}
        for _ in range(2):
            upload = client.post("/api/videos", files=payload, headers={"Idempotency-Key": "upload-1"})
            assert upload.status_code in (200, 201), upload.text
        item = upload.json()["video"]
        assert 0.9 < item["duration"] < 1.1 and item["is_fixture"] is False
        assert len(client.get("/api/videos").json()["videos"]) == 1
        preview = client.get(item["url"], headers={"Range": "bytes=0-31"})
        assert preview.status_code == 206 and preview.headers["content-type"] == "video/mp4"
        assert b"ftyp" in preview.content
        assert client.post("/api/videos", files={"file": ("bad.mov", b"not a video")}).status_code == 422
        media_path = tmp_path / "data" / "media" / f"{item['id']}.mp4"
        assert subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                        "-show_entries", "stream=codec_name,pix_fmt", "-of", "csv=p=0",
                                        str(media_path)], text=True).strip() == "h264,yuv420p"


def test_browser_origin_guard(review):
    client, _ = review
    assert client.get("/api/videos", headers={"Host": "attacker.example"}).status_code == 400
    assert client.post("/api/videos/fixture/shots", json={"time_seconds": 1},
                       headers={"Origin": "https://another-site.invalid"}).status_code == 403


def test_imported_model_proposal_is_reviewable_and_retry_keeps_the_edit(review):
    import hashlib
    from app.proposals import import_proposals

    client, data = review
    media_sha = hashlib.sha256((data / "media/fixture.mp4").read_bytes()).hexdigest()
    packet = {"input_sha256": media_sha, "proposals": [
        {"time_seconds": 8.25, "outcome": "unknown", "source": "model", "status": "candidate"}
    ]}
    view = import_proposals(data, "fixture", packet)
    proposal = next(shot for shot in view["shots"] if shot["source"] == "model")
    assert box(view["stats"]) == (3, 1, 1, 1, 2, 50)
    assert proposal["status"] == "candidate" and proposal["outcome"] == "unknown"
    change = client.patch(f"/api/videos/fixture/shots/{proposal['id']}",
                          json={"status": "confirmed", "outcome": "made", "points": 2}).json()
    assert box(change["stats"]) == (4, 2, 1, 1, 3, 200 / 3)
    assert import_proposals(data, "fixture", packet) == change
    with pytest.raises(ValueError, match="video bytes"):
        import_proposals(data, "fixture", {**packet, "input_sha256": "0" * 64})
