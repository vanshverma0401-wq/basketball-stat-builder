import base64
import subprocess
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.server import create_app
from app.store import Store, install_fixture


BOARD = "/api/videos/review"
EVIDENCE = BOARD + "/outcome-evidence"
RELEASE = BOARD + "/release-evidence"
QUEUE = BOARD + "/queue-evidence"


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    source = tmp_path_factory.mktemp("outcome-evidence") / "source.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=s=160x120:r=24:d=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
    ], check=True, timeout=10)
    return source


def test_strip_uses_native_timestamps_and_crops_without_editing_shots(tmp_path, video):
    install_fixture(tmp_path, "review", "Review", 2, video, [])
    store = Store(tmp_path)
    store.add_v3_cues("review", [(0.4, 0.9)])
    times = [0, 0.4, 0.9, 1.5, 2]
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        before = client.get(BOARD).json()
        response = client.get(EVIDENCE, params=[*(('t', t) for t in times), ('x', 0.7), ('y', 0.3)])
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        batch = response.json()
        assert 0 < batch["width"] < 160 and 0 < batch["height"] < 120
        rows = batch["frames"]
        assert [row["requested_seconds"] for row in rows] == times
        assert [row["time_seconds"] for row in rows] == pytest.approx([0, 10 / 24, 22 / 24, 1.5, 47 / 24])
        assert all(base64.b64decode(row["jpeg_base64"], validate=True).startswith(b"\xff\xd8") for row in rows)
        nearer_edge = client.get(EVIDENCE, params={"t": 0.9, "x": 1, "y": 0}).json()
        assert nearer_edge["frames"][0]["jpeg_base64"] != rows[2]["jpeg_base64"]
        assert client.get(BOARD).json() == before


def test_strip_rejects_invalid_requests_and_unknown_video(tmp_path):
    path = tmp_path / "unreadable.mp4"
    path.write_bytes(b"unreadable video")
    install_fixture(tmp_path, "review", "Review", 20, path, [])
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        for params in ({}, {"t": "nan"}, {"t": -1}, {"t": 21},
                       {"t": 0.5, "x": 0.4}, {"t": 0.5, "x": 1.1, "y": 0.4},
                       {"t": [10, 2]}, {"t": [1, 7]}, {"t": list(range(9))}):
            assert client.get(EVIDENCE, params=params).status_code == 422
        assert client.get(EVIDENCE.replace("review", "missing"), params={"t": 1}).status_code == 404
        response = client.get(EVIDENCE, params={"t": 1})
        assert response.status_code == 422 and "read" in response.json()["detail"].lower()


def test_release_evidence_exposes_native_neighbors_at_full_frame_without_saving(tmp_path, video):
    install_fixture(tmp_path, "review", "Review", 2, video, [])
    Store(tmp_path).add_v3_cues("review", [(1, 1.6)])
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        before = client.get(BOARD).json()
        overview = client.get(RELEASE, params={"t": 0.95, "span": 0.7})
        assert overview.status_code == 200, overview.text
        assert overview.headers["cache-control"] == "no-store"
        assert overview.headers["server-timing"].startswith("release-evidence;dur=")
        assert overview.json()["width"] == 160 and overview.json()["height"] == 120
        overview_frames = overview.json()["frames"]
        assert len(overview_frames) == 9
        assert overview_frames[0]["time_seconds"] == pytest.approx(6 / 24)
        assert overview_frames[-1]["time_seconds"] == pytest.approx(40 / 24)

        adjacent = client.get(RELEASE, params={"t": 1, "span": 0}).json()["frames"]
        assert [row["time_seconds"] for row in adjacent] == pytest.approx([frame / 24 for frame in range(20, 29)])
        assert all(base64.b64decode(row["jpeg_base64"], validate=True).startswith(b"\xff\xd8") for row in adjacent)
        end = client.get(RELEASE, params={"t": 2, "span": 0}).json()["frames"]
        assert len(end) == 9 and end[-1]["time_seconds"] == pytest.approx(47 / 24)
        assert client.get(BOARD).json() == before

        for params in ({}, {"t": "nan"}, {"t": -1}, {"t": 2.1}, {"t": 1, "span": -0.1}, {"t": 1, "span": 1.3}):
            assert client.get(RELEASE, params=params).status_code == 422
        missing = client.get(RELEASE.replace("review", "missing"), params={"t": 1})
        assert missing.status_code == 404


def test_queue_loads_wide_release_and_rim_evidence_together_without_saving(tmp_path, video):
    install_fixture(tmp_path, "review", "Review", 2, video, [])
    Store(tmp_path).add_v3_cues("review", [(0.5, 0.9)])
    cards = [{"key": "cue:1", "release": .5, "evidence": .9},
             {"key": "bookmark:1", "release": .92}, {"key": "bookmark:2", "release": 1.9}]
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        before = client.get(BOARD).json()
        response = client.post(QUEUE, json={"cards": cards, "x": .65, "y": .4})
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["server-timing"].startswith("queue-evidence;dur=")
        rows = response.json()["cards"]
        assert [row["key"] for row in rows] == [card["key"] for card in cards]
        assert all("error" not in row for row in rows)
        assert rows[0]["wide"]["width"] == 160 and rows[0]["wide"]["height"] == 120
        assert rows[0]["rim"]["width"] < 160 and rows[0]["rim"]["height"] < 120
        assert [frame["time_seconds"] for frame in rows[0]["wide"]["frames"]] == pytest.approx([6 / 24, .5, 18 / 24])
        assert [frame["time_seconds"] for frame in rows[0]["rim"]["frames"]] == pytest.approx([16 / 24, 22 / 24, 27 / 24, 33 / 24, 40 / 24])
        for row in rows:
            for group in ("wide", "rim"):
                frames = row[group]["frames"]
                timestamps = [frame["time_seconds"] for frame in frames]
                assert timestamps == sorted(set(timestamps))
                assert timestamps[-1] < 2
                assert all(base64.b64decode(frame["jpeg_base64"], validate=True).startswith(b"\xff\xd8") for frame in frames)
        assert client.get(BOARD).json() == before


def test_queue_rejects_invalid_or_other_clip_requests(tmp_path, video):
    install_fixture(tmp_path, "review", "Review", 2, video, [])
    install_fixture(tmp_path, "longer", "Longer", 20, video, [])
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        card = {"key": "one", "release": 1}
        for body in ({}, {"cards": []}, {"cards": [card] * 6}, {"cards": [card, card]},
                     {"cards": [{**card, "release": -1}]}, {"cards": [{**card, "release": "NaN"}]},
                     {"cards": [{**card, "evidence": "Infinity"}]}, {"cards": [{**card, "release": 2.1}]},
                     {"cards": [{**card, "evidence": 2.1}]}, {"cards": [card], "x": 0.4},
                     {"cards": [card], "x": -1, "y": .4}, {"cards": [{**card, "video_id": "longer"}]}):
            assert client.post(QUEUE, json=body).status_code == 422
        assert client.post(QUEUE.replace("review", "missing"), json={"cards": [card]}).status_code == 404
        assert client.post(QUEUE.replace("review", "longer"), json={"cards": [{**card, "evidence": 12}]}).status_code == 422
        assert client.post(QUEUE, json={"cards": [card]}, headers={"Origin": "http://example.org"}).status_code == 403


def test_queue_keeps_reliable_cards_when_one_decode_needs_retry(tmp_path, video, monkeypatch):
    from app import evidence

    install_fixture(tmp_path, "review", "Review", 2, video, [])
    original = evidence.render_queue_card

    def sometimes_busy(media, duration, release, outcome, x, y):
        if release == .5:
            raise evidence.EvidenceBusy("The frame evidence reader is busy. Try again.")
        return original(media, duration, release, outcome, x, y)

    monkeypatch.setattr(evidence, "render_queue_card", sometimes_busy)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        response = client.post(QUEUE, json={"cards": [{"key": "waiting", "release": .5},
                                                       {"key": "ready", "release": 1.5}]})
        assert response.status_code == 200, response.text
        waiting, ready = response.json()["cards"]
        assert waiting == {"key": "waiting", "error": "The frame evidence reader is busy. Try again."}
        assert ready["key"] == "ready" and ready["wide"]["frames"] and ready["rim"]["frames"]


def test_guarded_manual_creation_undo_preserves_cue_and_observed_native_outcome(tmp_path, video):
    install_fixture(tmp_path, "review", "Review", 2, video, [])
    cue = Store(tmp_path).add_v3_cues("review", [(0.4, 0.9)])[0]["shots"][0]
    route = BOARD + "/shots"
    creation_key, undo_key = str(uuid4()), str(uuid4())
    save = {"time_seconds": 25 / 24, "kind": "free_throw", "outcome": "missed", "status": "confirmed"}
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        created = client.post(route, json=save, headers={"Idempotency-Key": creation_key})
        assert created.status_code == 201
        shot_id = created.json()["saved_shot_id"]
        shots = {row["id"]: row for row in created.json()["shots"]}
        assert shots[cue["id"]] == cue
        assert shots[shot_id]["time_seconds"] == save["time_seconds"] and shots[shot_id]["outcome"] == "missed"
        assert created.json()["stats"]["free_throws"]["missed"] == 1
        replay = client.post(route, json=save, headers={"Idempotency-Key": creation_key})
        assert replay.status_code == 201 and replay.json() == created.json()

        guard = {"Idempotency-Key": undo_key, "X-Undo-Creation-Key": creation_key}
        wrong = client.patch(f"{route}/{cue['id']}", json={}, headers=guard)
        assert wrong.status_code == 409
        undone = client.patch(f"{route}/{shot_id}", json={}, headers=guard)
        assert undone.status_code == 200
        assert undone.json()["stats"]["free_throws"]["attempts"] == 0
        assert undone.json()["shots"] == [cue]
        assert client.patch(f"{route}/{shot_id}", json={}, headers=guard).json() == undone.json()
        assert client.patch(f"{route}/{shot_id}", json={"status": "confirmed"}).status_code == 409
        late_save = client.post(route, json=save, headers={"Idempotency-Key": creation_key})
        assert late_save.json()["saved_shot_id"] == shot_id
        assert late_save.json()["stats"]["free_throws"]["attempts"] == 0

        changed_key = str(uuid4())
        made = client.post(route, json={**save, "outcome": "made", "time_seconds": 45 / 24},
                           headers={"Idempotency-Key": changed_key})
        assert made.json()["stats"]["free_throws"]["made"] == 1
        changed = f"{route}/{made.json()['saved_shot_id']}"
        assert client.patch(changed, json={"outcome": "missed"}).status_code == 200
        assert client.patch(changed, json={}, headers={"Idempotency-Key": str(uuid4()),
                   "X-Undo-Creation-Key": changed_key}).status_code == 409
        assert client.get(BOARD).json()["stats"]["free_throws"]["missed"] == 1

        actual_release = 10 / 24
        resolved = client.patch(f"{route}/{cue['id']}", json={**save, "outcome": "made", "time_seconds": actual_release},
                                headers={"Idempotency-Key": str(uuid4()), "X-Expected-Cue-Time": "0.4",
                                         "X-Expected-Cue-Revision": "0"})
        assert resolved.status_code == 200, resolved.text
        saved_cue = next(row for row in resolved.json()["shots"] if row["id"] == cue["id"])
        assert saved_cue["time_seconds"] == actual_release and saved_cue["outcome"] == "made"
