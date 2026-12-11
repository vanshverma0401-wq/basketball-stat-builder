from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import propose_attempts_fixed_portrait as candidate


RIM = (101.25, 232)


def observations(rows):
    frames = [[] for _ in range(max(row[0] for row in rows) + 1)]
    for n, x, y, area in rows:
        frames[n].append(candidate.tuned.Blob(x, y, area, True))
    return frames


def test_isolated_upper_backboard_fragment_does_not_support_false_descent():
    frames = observations([
        (83, 85, 215, 18),
        (85, 85, 202.67, 21), (88, 90.25, 210.75, 4),
        (91, 90.29, 235.29, 7), (93, 89.4, 240.2, 5),
    ])
    old = list(candidate.v3.supplemental_evidence(frames, RIM, 0))
    assert [(event.cue.review, event.cue.evidence) for event in old] == [(6.843, 7.75)]
    assert candidate.supplement([], frames, RIM, 0) == []


def test_static_edge_cannot_supply_link_even_with_similar_component_area():
    frames = observations([
        (85, 85, 202.67, 21), (86, 85.5, 203, 20), (88, 90.25, 210.75, 4),
        (91, 90.29, 235.29, 7), (93, 89.4, 240.2, 5),
    ])
    assert list(candidate.v3.supplemental_evidence(frames, RIM, 0))
    assert candidate.supplement([], frames, RIM, 0) == []


FLIGHT = [
    (219, 145.19, 205.60, 84), (220, 137.0, 205.0, 82), (222, 121.14, 211.65, 72),
    (225, 102.5, 237.5, 4), (226, 93.83, 245.33, 12),
]


def test_coherent_approach_keeps_cue_through_weak_rim_fragments():
    actual = candidate.supplement([], observations(FLIGHT), RIM, 0)
    assert [(event["time_seconds"], event["evidence_time_seconds"]) for event in actual] == [(18.01, 18.833)]
    assert actual[0]["outcome"] == "unknown"


def test_duplicate_merge_keeps_primary_and_a_quick_distinct_followup():
    second_flight = [(n + 14, x, y, area) for n, x, y, area in FLIGHT]
    original = [{"time_seconds": 18.0, "evidence_time_seconds": 18.9, "outcome": "unknown"}]
    actual = candidate.supplement(original, observations(FLIGHT + second_flight), RIM, 0)
    assert actual[0] is original[0]
    assert [(event["time_seconds"], event["evidence_time_seconds"]) for event in actual[1:]] == [(19.177, 20.0)]


@pytest.mark.parametrize(("camera", "dimensions"), [
    ("unspecified", (1080, 1920)), ("moving", (1080, 1920)), ("fixed", (1920, 1080)),
])
def test_no_supplement_for_unspecified_moving_or_landscape(monkeypatch, camera, dimensions):
    original = [{"time_seconds": 2.0}]
    monkeypatch.setattr(candidate.v3, "proposals", lambda *_: original)
    monkeypatch.setattr(candidate.calibrated, "display_dimensions", lambda _: dimensions)
    def unexpected_decode(*_):
        raise AssertionError("ineligible footage cannot use the portrait branch")
    monkeypatch.setattr(candidate.calibrated, "portrait_observations", unexpected_decode)
    assert candidate.proposals(Path("video.mp4"), (0.5, 0.2), camera=camera) is original
