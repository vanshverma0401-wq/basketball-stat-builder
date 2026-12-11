import csv
from io import StringIO

from fastapi.testclient import TestClient

from app.server import create_app
from app.store import install_fixture


def test_export_contains_only_confirmed_shots_from_the_selected_video(tmp_path):
    media = tmp_path / "fixture.mp4"
    media.write_bytes(b"synthetic store fixture")
    data = tmp_path / "review"
    sample = dict(kind="field_goal", outcome="made", points=2, tag="layup", status="confirmed")
    install_fixture(data, "fixture", "=FORMULA_TITLE", 8, media, [
        {**sample, "time_seconds": 5, "status": "dismissed"},
        {**sample, "time_seconds": 3, "outcome": "unknown", "points": None, "tag": None},
        {**sample, "time_seconds": 2},
        {**sample, "time_seconds": 1, "kind": "free_throw", "outcome": "missed", "points": None, "tag": None},
        {**sample, "time_seconds": 4, "status": "candidate"},
    ])
    install_fixture(data, "other", "Unrelated", 8, media, [{**sample, "time_seconds": 6}])
    with TestClient(create_app(data), base_url="http://localhost") as client:
        response = client.get("/api/videos/fixture/export.csv")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["content-disposition"] == 'attachment; filename="basketball-shots.csv"'
        assert response.headers["cache-control"] == "no-store"
        assert list(csv.reader(StringIO(response.text))) == [
            ["time_seconds", "kind", "outcome", "points", "tag"],
            ["1.0", "free_throw", "missed", "", ""],
            ["2.0", "field_goal", "made", "2", "layup"],
            ["3.0", "field_goal", "unknown", "", ""],
        ]
        assert client.get("/api/videos/missing/export.csv").status_code == 404
