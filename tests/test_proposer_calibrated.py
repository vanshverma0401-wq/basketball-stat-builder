import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import propose_attempts_calibrated as c


def evidence(index, review, detected, origin="sparse_descent"):
    point = c.tuned.Blob(62, 38, 10, False)
    return c.v3.Evidence(c.v3.v2.Cue(review, detected, origin), ((index, point),))


def test_portrait_removes_shape_distortion_without_changing_landscape_setup():
    assert c.portrait_shape(1080, 1920) == (270, 480)
    assert c.portrait_shape(1920, 1080) is None
    assert c.canonical_crop((270, 480), (0.5, 0.25)) == ((68,61,134,79), (67,59))


def test_portrait_fallback_ignores_sample_support_in_baseline_warmup():
    early, late = evidence(6, 0.0, 0.5), evidence(24, 1.76, 2.5)
    assert c.after_background([early, late]) == [late]


def test_preserves_original_v3_and_merges_only_near_duplicates():
    original = [{"time_seconds": 15.093, "evidence_time_seconds": 15.75,
                 "proposal_origin": "tuned_track", "status": "candidate", "outcome": "unknown"}]
    duplicate = evidence(184, 15.093, 16.0)
    distinct = evidence(290, 23.927, 24.75)
    markers = c.add_portrait_descents(original, [duplicate, distinct])
    assert markers[0] == original[0]
    assert len(markers) == 2 and markers[1]["time_seconds"] == 23.927
    assert markers[1]["proposal_origin"] == "portrait_sparse_descent"
    assert markers[1]["status"] == "candidate" and markers[1]["outcome"] == "unknown"


def test_landscape_uses_exact_v3_without_decoding_portrait(monkeypatch):
    baseline = [{"time_seconds": 12.927}]
    monkeypatch.setattr(c, "display_dimensions", lambda _: (1920, 1080))
    monkeypatch.setattr(c.v3, "proposals", lambda *_: baseline)
    def no_portrait_decode(*_):
        raise AssertionError("landscape must not use alternate geometry")
    monkeypatch.setattr(c, "portrait_observations", no_portrait_decode)
    assert c.proposals(Path("landscape.mp4"), (0.5, 0.25)) is baseline
