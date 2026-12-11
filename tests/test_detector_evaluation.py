import pytest

from scripts.evaluate_proposals import match_times, score_events


def events(*timestamps):
    return [{"time_seconds": t} for t in timestamps]


def test_matching_prioritizes_count_over_the_closest_first_pair():
    assert match_times([1, 2.3], [.15, 1.55]) == [(0, 0), (1, 1)]


def test_matching_minimizes_total_error_and_counts_duplicate_alerts():
    scores = score_events(events(2, 6), events(1.6, 2.1, 5.5, 7), [[0, 10]])
    assert [(m["label_index"], m["prediction_index"]) for m in scores["matches"]] == [(0, 1), (1, 2)]
    assert scores["false_positive_indices"] == [0, 3]
    assert scores["metrics"]["false_alerts_per_minute"] == 12
    assert scores["metrics"]["mean_absolute_error_seconds"] == pytest.approx(.3)
    assert scores["metrics"]["mean_signed_error_seconds"] == pytest.approx(-.2)


def test_one_second_is_inclusive_and_score_intervals_are_half_open():
    scores = score_events(events(1.5, 6.25, 9), events(2.5, 4, 4.99, 5.5, 8, 9), [[0, 4], [5, 9]])
    assert [(m["label_index"], m["prediction_index"]) for m in scores["matches"]] == [(0, 0), (1, 3)]
    assert scores["unscored_prediction_indices"] == [1, 2, 5]
    assert scores["unscored_label_indices"] == [2]
    assert scores["metrics"]["scored_seconds"] == 8
    assert not match_times([1.5], [2.500001])


def test_no_cues_and_unscorable_gaps():
    scores = score_events(events(4), [], [[0, 4.5], [4.6, 8]])
    assert scores["metrics"]["precision"] is None
    assert scores["metrics"]["recall"] == 0
    assert scores["metrics"]["mean_absolute_error_seconds"] is None
    separated = score_events(events(4.4), events(4.7), [[0, 4.5], [4.6, 8]])
    assert separated["metrics"]["tp"] == 0
    assert separated["metrics"]["fp"] == separated["metrics"]["fn"] == 1
