import pytest

from scripts.evaluate_second_pilot import assert_separate_recordings, resolve_versions


def clip(day, session, source, digest):
    return {"label": {"recording_date": day, "session": session, "source_path": source,
                      "video_sha256": digest, "id": session}}


def test_fresh_selection_refuses_an_alternate_cut_from_a_prior_recording_day():
    prior = [clip("2026-09-06", "old", "/synthetic-fixtures/old.mov", "old-hash")]
    with pytest.raises(ValueError, match="recording date"):
        assert_separate_recordings([clip("2026-09-06", "renamed", "/synthetic-fixtures/other.mov", "new-hash")], prior)
    with pytest.raises(ValueError, match="source"):
        assert_separate_recordings([clip("2026-09-07", "renamed", "/synthetic-fixtures/old.mov", "new-hash")], prior)
    assert_separate_recordings([clip("2025-09-06", "new", "/synthetic-fixtures/new.mov", "new-hash")], prior)


def test_fresh_selection_does_not_count_two_clips_from_one_session():
    a = clip("2026-03-03", "same", "/synthetic-fixtures/a.mov", "a-hash")
    b = clip("2026-03-04", "same", "/synthetic-fixtures/b.mov", "b-hash")
    with pytest.raises(ValueError, match="session"):
        assert_separate_recordings([a, b], [])


def test_correct_main_comparator_and_pinned_candidate(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    from scripts.evaluate_second_pilot import core, CURRENT_TUNED
    for name in ("propose_attempts.py", "propose_attempts_tuned.py"):
        (scripts / name).write_bytes((core.ROOT / "scripts" / name).read_bytes())
    candidate = scripts / "propose_attempts_v2.py"
    candidate.write_text("# candidate\n")
    sources, dependencies = resolve_versions(scripts, core.sha(candidate))
    assert sources["baseline"]["file"] == "propose_attempts_tuned.py"
    assert sources["baseline"]["sha256"] == CURRENT_TUNED
    assert sources["tuned"]["file"] == candidate.name
    assert dependencies["propose_attempts.py"] == core.BASELINE_SHA256
    assert set(resolve_versions(scripts, None)[0]) == {"baseline"}
    candidate.write_text("# edited candidate\n")
    with pytest.raises(ValueError, match="Candidate"):
        resolve_versions(scripts, "0" * 64)
