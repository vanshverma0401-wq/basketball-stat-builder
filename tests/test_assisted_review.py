import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from app import server
from app.store import install_fixture


def board(tmp_path):
    root = tmp_path / "review"
    clip = tmp_path / "private.mp4"
    clip.write_bytes(b"private video fixture")
    install_fixture(root, "review", "Private review", 12, clip, [])
    return root


def packet(media, *times):
    return {
        "input_sha256": hashlib.sha256(Path(media).read_bytes()).hexdigest(),
        "proposals": [
            {"time_seconds": t, "evidence_time_seconds": t + .6, "source": "model",
             "status": "candidate", "outcome": "unknown"} for t in times
        ],
    }


def test_assist_rerun_preserves_correction_rejection_and_manual_review(tmp_path, monkeypatch):
    root = board(tmp_path)
    calls = []

    def detector(path, rim):
        calls.append(rim)
        return packet(path, 2.0, 5.0) if len(calls) == 1 else packet(path, 2.083, 5.0)

    monkeypatch.setattr(server, "run_v3", detector)
    route = "/api/videos/review"
    with TestClient(server.create_app(root), base_url="http://localhost") as client:
        assert client.get(route).json()["shots"] == []
        assert calls == []
        response = client.post(route + "/suggestions", json={"rim": [.49, .45]})
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["suggestions"]["added"] == 2 and view["suggestions"]["proposed"] == 2
        assert view["stats"]["attempts"] == 0
        a, b = view["shots"]
        assert all(row["status"] == "candidate" and row["outcome"] == "unknown" for row in (a, b))
        edit = {"time_seconds": 2.43, "status": "confirmed", "outcome": "made", "points": 2, "tag": "layup"}
        assert client.patch(f"{route}/shots/{a['id']}", json=edit).status_code == 200
        assert client.patch(f"{route}/shots/{b['id']}", json={"status": "dismissed"}).status_code == 200
        response = client.post(route + "/suggestions", json={"rim": [.491, .45]})
        assert response.status_code == 200 and response.json()["suggestions"]["added"] == 0
        assert client.post(route + "/shots", json={"time_seconds": 8, "outcome": "missed",
                                                "points": 3, "tag": "jump"}).status_code == 201
    with TestClient(server.create_app(root), base_url="http://localhost") as client:
        final = client.get(route).json()
        assert len(final["shots"]) == 3
        assert next(x for x in final["shots"] if x["id"] == b["id"])["status"] == "dismissed"
        saved = next(x for x in final["shots"] if x["id"] == a["id"])
        assert all(saved[key] == value for key, value in edit.items())
        assert tuple(final["stats"][key] for key in ("attempts", "made", "missed", "fg_pct")) == (2, 1, 1, 50)


def test_invalid_rim_and_failed_detector_leave_manual_review_available(tmp_path, monkeypatch):
    root = board(tmp_path)
    with TestClient(server.create_app(root), base_url="http://localhost") as client:
        assert client.post("/api/videos/review/suggestions", json={"rim": [0, .5]}).status_code == 422
        calls = []

        def broken(*parts):
            calls.append(parts)
            raise server.SuggestionError("V3 could not complete. Continue manual review or retry.")

        monkeypatch.setattr(server, "run_v3", broken)
        response = client.post("/api/videos/review/suggestions", json={"rim": [.5, .5]})
        assert response.status_code == 503 and "manual review" in response.json()["detail"]
        assert len(calls) == 1
        assert client.post("/api/videos/review/shots", json={"time_seconds": 3, "outcome": "made"}).status_code == 201
