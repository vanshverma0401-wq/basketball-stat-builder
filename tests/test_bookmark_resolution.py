from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.server import create_app
from app.store import Store, install_fixture


BOARD = "/api/videos/review"


@pytest.fixture
def review(tmp_path):
    root = tmp_path / "review"
    media = tmp_path / "source.mp4"
    media.write_bytes(b"test video")
    install_fixture(root, "review", "Review", 16, media, [])
    install_fixture(root, "other", "Other video", 16, media, [])
    with TestClient(create_app(root), base_url="http://localhost") as client:
        yield client, Store(root)


def seed(store, time=5.2, video_id="review"):
    board, _ = store.add_v3_cues(video_id, [(time, time + 0.6)])
    return next(shot for shot in board["shots"] if shot["time_seconds"] == time)


def route(shot, video_id="review"):
    return f"/api/videos/{video_id}/shots/{shot['id']}"


def resolve_headers(shot, key=None):
    return {"Idempotency-Key": key or str(uuid4()),
            "X-Expected-Cue-Time": str(shot["bookmark_anchor_time"]),
            "X-Expected-Cue-Revision": str(shot["bookmark_revision"])}


def undo_headers(resolve, key=None):
    return {"Idempotency-Key": key or str(uuid4()),
            "X-Undo-Bookmark-Key": resolve["Idempotency-Key"]}


def confirmation(time=4.2, **updates):
    return {"time_seconds": time, "kind": "free_throw", "status": "confirmed", "outcome": "made", **updates}


def by_id(board, shot):
    return next(row for row in board["shots"] if row["id"] == shot["id"])


def test_resolves_same_row_at_inclusive_boundary_and_retries_current_board(review):
    client, store = review
    cue = seed(store)
    assert cue["bookmark_anchor_time"] == 5.2 and cue["bookmark_matchable"] is True
    headers = resolve_headers(cue)
    command = confirmation(points=3)
    first = client.patch(route(cue), json=command, headers=headers)
    assert first.status_code == 200, first.text
    saved = by_id(first.json(), cue)
    assert saved["bookmark_anchor_time"] == 5.2 and not saved["bookmark_matchable"]
    assert saved["time_seconds"] == 4.2 and saved["points"] is None
    assert saved["bookmark_revision"] > cue["bookmark_revision"]
    assert len(first.json()["shots"]) == 1 and first.json()["stats"]["free_throws"]["made"] == 1
    assert client.patch(route(cue), json={"outcome": "missed"}).status_code == 200
    retry = client.patch(route(cue), json=command, headers=headers)
    assert retry.status_code == 200 and by_id(retry.json(), cue)["outcome"] == "missed"
    assert client.patch(route(cue), json=confirmation(outcome="missed"), headers=headers).status_code == 409


def test_read_only_evidence_anchor_survives_confirmation_and_reload(review):
    client, store = review
    cue = seed(store)
    assert cue["evidence_time_seconds"] == pytest.approx(5.8)
    response = client.patch(route(cue), json=confirmation(4.95), headers=resolve_headers(cue))
    assert response.status_code == 200
    saved = by_id(client.get(BOARD).json(), cue)
    assert saved["time_seconds"] == 4.95 and saved["outcome"] == "made"
    assert saved["evidence_time_seconds"] == cue["evidence_time_seconds"]
    manual = client.post(BOARD + "/shots", json=confirmation(7))
    assert manual.status_code == 201
    row = next(shot for shot in manual.json()["shots"] if shot["source"] == "manual")
    assert "evidence_time_seconds" not in row


@pytest.mark.parametrize("neighbor", ["saved", "dismissed", "edited", "competing", "anchor"])
def test_neighboring_rows_block_inclusive_bookmark_boundaries(review, neighbor):
    client, store = review
    cue = seed(store, 4.4)
    if neighbor in {"saved", "dismissed"}:
        status = "confirmed" if neighbor == "saved" else "dismissed"
        assert client.post(BOARD + "/shots", json={"time_seconds": 3.2, "status": status}).status_code == 201
    else:
        other = seed(store, 3.2 if neighbor in {"competing", "anchor"} else 12)
        if neighbor == "anchor":
            assert client.patch(route(other), json={"time_seconds": 11, "status": "dismissed"}).status_code == 200
        if neighbor == "edited":
            assert client.patch(route(other), json={"time_seconds": 5.2, "status": "confirmed",
                                                   "outcome": "missed"}).status_code == 200
    before = client.get(BOARD).json()
    assert client.patch(route(cue), json=confirmation(), headers=resolve_headers(cue)).status_code == 409
    assert client.get(BOARD).json() == before and by_id(before, cue)["bookmark_matchable"] is True


def test_bare_model_and_reverted_ordinary_edit_are_not_automatic_targets(review):
    client, store = review
    bare = store.add_proposals("review", [("legacy", {"time_seconds": 3, "kind": "field_goal",
                               "outcome": "unknown", "points": None, "tag": None, "status": "candidate"})])["shots"][0]
    assert not bare.get("bookmark_matchable")
    headers = resolve_headers({"bookmark_anchor_time": 3, "bookmark_revision": 0})
    assert client.patch(route(bare), json=confirmation(3), headers=headers).status_code == 409
    cue = seed(store, 8)
    assert client.patch(route(cue), json={"status": "dismissed"}).status_code == 200
    assert client.patch(route(cue), json={"status": "candidate", "time_seconds": 8}).status_code == 200
    current = by_id(client.get(BOARD).json(), cue)
    assert not current["bookmark_matchable"]
    assert client.patch(route(cue), json=confirmation(8), headers=resolve_headers(current)).status_code == 409


def test_pre_upgrade_v3_anchor_remains_visible_and_blocks_without_becoming_eligible(review):
    client, store = review
    old = seed(store, 4.2)
    # Simulate a database from before the private bookmark tables existed.
    with store.connect(write=True) as db:
        db.execute("DROP TABLE bookmark_receipts")
        db.execute("DROP TABLE bookmark_shot_state")
    Store(store.root)
    legacy = by_id(client.get(BOARD).json(), old)
    assert legacy["bookmark_anchor_time"] == 4.2
    assert legacy["bookmark_matchable"] is False and "bookmark_revision" not in legacy
    assert client.patch(route(legacy), json={"time_seconds": 11, "status": "dismissed"}).status_code == 200
    fresh = seed(store, 4.7)
    assert client.patch(route(fresh), json=confirmation(), headers=resolve_headers(fresh)).status_code == 409


def test_explicit_unchanged_ordinary_patch_invalidates_a_stale_display(review):
    client, store = review
    cue = seed(store)
    ordinary = client.patch(route(cue), json={"outcome": "unknown"})
    assert ordinary.status_code == 200
    current = by_id(ordinary.json(), cue)
    assert current == {**cue, "bookmark_matchable": False, "bookmark_revision": cue["bookmark_revision"] + 1}
    assert client.patch(route(cue), json=confirmation(), headers=resolve_headers(cue)).status_code == 409


def test_stale_boundary_controls_partial_and_wrong_clip_fail_without_side_effects(review):
    client, store = review
    cue = seed(store)
    headers = resolve_headers(cue)
    stale = {**headers, "X-Expected-Cue-Time": "5.20000000000000000001"}
    assert client.patch(route(cue), json=confirmation(), headers=stale).status_code == 409
    assert client.patch(route(cue, "other"), json=confirmation(), headers=headers).status_code == 404
    for edit in ({"outcome": "made"}, confirmation(4.199999), confirmation(16.000001),
                 confirmation(outcome="unknown"), confirmation(status="candidate")):
        assert client.patch(route(cue), json=edit, headers=headers).status_code == 422
    for bad in ({"Idempotency-Key": str(uuid4())}, {**headers, "Idempotency-Key": "bad"},
                {**headers, "X-Expected-Cue-Time": "NaN"}, {**headers, "X-Expected-Cue-Revision": "-1"},
                {**headers, "X-Expected-Cue-Revision": "9999999999999999999"}):
        assert client.patch(route(cue), json=confirmation(), headers=bad).status_code == 422
    assert client.get(BOARD).json()["shots"] == [cue]
    assert client.patch(route(cue), json=confirmation(6.2), headers=headers).status_code == 200


def test_receipt_cannot_be_reused_for_another_clip(review):
    client, store = review
    cue, other = seed(store), seed(store, 11, "other")
    headers = resolve_headers(cue)
    assert client.patch(route(cue), json=confirmation(), headers=headers).status_code == 200
    wrong = resolve_headers(other, headers["Idempotency-Key"])
    assert client.patch(route(other, "other"), json=confirmation(11), headers=wrong).status_code == 409
    assert client.get("/api/videos/other").json()["shots"] == [other]


def test_undo_restores_pristine_state_on_new_revision_and_old_retries_do_not_replay(review):
    client, store = review
    cue = seed(store)
    resolve = resolve_headers(cue)
    command = confirmation(tag="jump")
    assert client.patch(route(cue), json=command, headers=resolve).status_code == 200
    undo = undo_headers(resolve)
    response = client.patch(route(cue), json={}, headers=undo)
    assert response.status_code == 200, response.text
    current = by_id(response.json(), cue)
    assert current == {**cue, "bookmark_revision": cue["bookmark_revision"] + 2}
    assert client.patch(route(cue), json={}, headers=undo_headers(resolve)).status_code == 409
    assert client.patch(route(cue), json=confirmation(), headers=resolve_headers(cue)).status_code == 409
    assert client.patch(route(cue), json=command, headers=resolve).json()["shots"] == [current]
    assert client.patch(route(cue), json=confirmation(), headers=resolve_headers(current)).status_code == 200
    assert client.patch(route(cue), json={}, headers=undo).status_code == 200
    assert by_id(client.get(BOARD).json(), cue)["status"] == "confirmed"


def test_undo_rejects_later_edits_even_when_saved_values_were_restored(review):
    client, store = review
    cue = seed(store)
    resolve = resolve_headers(cue)
    assert client.patch(route(cue), json=confirmation(), headers=resolve).status_code == 200
    assert client.patch(route(cue), json={"outcome": "missed"}).status_code == 200
    assert client.patch(route(cue), json={"outcome": "made"}).status_code == 200
    before = client.get(BOARD).json()
    assert client.patch(route(cue), json={"tag": None}, headers=undo_headers(resolve)).status_code == 422
    assert client.patch(route(cue), json={}, headers=undo_headers(resolve)).status_code == 409
    assert client.get(BOARD).json() == before


def test_parallel_guarded_confirm_only_mutates_once(review):
    client, store = review
    cue = seed(store)

    def patch(outcome):
        return client.patch(route(cue), json=confirmation(outcome=outcome), headers=resolve_headers(cue)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(patch, ["made", "missed"])) == [200, 409]
    assert by_id(client.get(BOARD).json(), cue)["bookmark_revision"] == 1


def test_explicit_queue_selection_distinguishes_close_attempts_and_blocks_exact_duplicate(review):
    client, store = review
    first, second = seed(store, 5.2), seed(store, 5.7)
    first_guard = {**resolve_headers(first), "X-Explicit-Cue-Selection": "1"}
    second_guard = {**resolve_headers(second), "X-Explicit-Cue-Selection": "1"}
    first_release, second_release = 312 / 60, 342 / 60

    # The ordinary bookmark remains strict about ambiguous neighborhood matches.
    assert client.patch(route(first), json=confirmation(first_release), headers=resolve_headers(first)).status_code == 409
    confirmed = client.patch(route(first), json=confirmation(first_release), headers=first_guard)
    assert confirmed.status_code == 200, confirmed.text
    assert by_id(confirmed.json(), first)["time_seconds"] == first_release
    assert by_id(confirmed.json(), second) == second
    assert client.patch(route(second), json=confirmation(first_release + .0001), headers=second_guard).status_code == 409
    assert client.patch(route(second), json=confirmation(second_release, outcome="missed"), headers=second_guard).status_code == 200

    current = client.get(BOARD).json()
    assert current["stats"]["free_throws"]["made"] == current["stats"]["free_throws"]["missed"] == 1
    assert client.patch(route(first), json=confirmation(first_release), headers=first_guard).json() == current
    stale = {**resolve_headers(second), "X-Explicit-Cue-Selection": "1"}
    assert client.patch(route(second), json={"status": "dismissed"}, headers=stale).status_code == 409
    assert client.patch(route(second, "other"), json=confirmation(second_release), headers=second_guard).status_code == 404


def test_queue_dismissal_guards_the_current_cue_and_undoes_only_that_cue(review):
    client, store = review
    cue, other = seed(store, 5.2), seed(store, 5.7)
    guard = {**resolve_headers(cue), "X-Explicit-Cue-Selection": "1"}
    rejection = {"status": "dismissed"}
    assert client.patch(route(cue), json={**rejection, "time_seconds": 7}, headers=guard).status_code == 422
    before = client.get(BOARD).json()
    dismissed = client.patch(route(cue), json=rejection, headers=guard)
    assert dismissed.status_code == 200, dismissed.text
    assert by_id(dismissed.json(), other) == by_id(before, other)
    assert by_id(dismissed.json(), cue)["status"] == "dismissed"
    undo = undo_headers(guard)
    restored = client.patch(route(cue), json={}, headers=undo)
    assert restored.status_code == 200, restored.text
    assert by_id(restored.json(), cue)["bookmark_matchable"] is True
    assert by_id(restored.json(), cue)["bookmark_revision"] == cue["bookmark_revision"] + 2
    # A request already applied stays idempotent after Undo; an unused stale key cannot apply.
    assert client.patch(route(cue), json=rejection, headers=guard).json() == restored.json()
    assert client.patch(route(cue), json=rejection, headers={**guard, "Idempotency-Key": str(uuid4())}).status_code == 409
