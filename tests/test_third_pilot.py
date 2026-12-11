from scripts.evaluate_third_pilot import event_delta, qualified


def scored(cues, matches):
    return {
        "raw_output": {"proposals": [dict(time_seconds=t, evidence_time_seconds=e) for t, e in cues]},
        "false_positive_indices": [i for i in range(len(cues)) if i not in matches],
        "unscored_prediction_indices": [],
        "matches": [dict(prediction_index=i, label_index=j) for i, j in matches.items()],
    }


def test_a_new_false_alert_is_visible_even_if_one_was_removed():
    old = scored([(1, 1.5), (2, 2.5)], {0: 0})
    new = scored([(1, 1.5), (3, 3.5), (4, 4.5)], {0: 0, 2: 1})
    change = event_delta(old, new)
    assert [x["after"]["review_seconds"] for x in change["new_false_alerts"]] == [3]
    assert [x["before"]["review_seconds"] for x in change["removed_false_alerts"]] == [2]
    assert change["gained_labels"] == [1] and change["lost_labels"] == []
    assert len(change["changes"]) == 3
    row = {"deltas": {"previous_to_candidate": change, "v2_to_candidate": event_delta(new, new)}}
    assert qualified([row]) is False


def test_identical_cue_can_change_match_and_keep_distinct_repetitions():
    before = scored([(1, 1.5), (1, 1.5), (2, 2.5)], {0: 1})
    after = scored([(1, 1.5), (2, 2.5)], {0: 2, 1: 1})
    change = event_delta(before, after)
    assert change["gained_labels"] == [2]
    assert [(x["before"]["review_seconds"], x["before"]["occurrence"], x["change"])
            for x in change["removed_false_alerts"]] == [(1, 2, "removed"), (2, 1, "reassigned")]
    assert [(x["before"]["label_index"], x["after"]["label_index"]) for x in change["changes"]
            if x["before"] and x["before"]["status"] == "tp"] == [(1, 2)]
    assert change["new_false_alerts"] == []


def test_clean_gain_requires_preserving_every_label_v2_already_detected():
    previous = scored([(1, 1.5)], {0: 0})
    v2 = scored([(1, 1.5), (2, 2.5)], {0: 0, 1: 1})
    healthy = scored([(1, 1.5), (2, 2.5), (3, 3.5)], {0: 0, 1: 1, 2: 2})
    loses_v2 = scored([(1, 1.5), (3, 3.5)], {0: 0, 1: 2})
    def result(candidate):
        return [{"deltas": {"previous_to_candidate": event_delta(previous, candidate),
                             "v2_to_candidate": event_delta(v2, candidate)}}]
    assert qualified(result(healthy))
    assert not qualified(result(loses_v2))
    assert not qualified(result(previous))
