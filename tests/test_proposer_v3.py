from scripts import propose_attempts_tuned as tuned
from scripts import propose_attempts_v2 as v2
from scripts.propose_attempts_v3 import Evidence, merge_with_evidence, primary_evidence, supplemental_evidence


def marker(times, points, origin):
    return Evidence(v2.Cue(*times, origin), tuple(
        (index, tuned.Blob(x, y, area, False)) for index, x, y, area in points
    ))


def march_like():
    already_seen = marker((27.010, 27.667), [
        (327, 63, 56.5, 4), (330, 73.08, 44.25, 12), (331, 72.8, 43.4, 5),
        (332, 77.75, 50.875, 8),
    ], "tuned_track")
    late = marker((28.343, 29.0), [
        (343, 72.8, 43.4, 5), (345, 69.3, 55.3, 47),
        (347, 67.25, 62.75, 4), (348, 67.7, 68.3, 10),
    ], "sparse_descent")
    frames = [[] for _ in range(351)]
    for n, blob in already_seen.samples + late.samples:
        frames[n].append(blob)
    frames[349].append(tuned.Blob(67.7, 68.3, 9, False))
    frames[350].append(tuned.Blob(67.7, 68.6, 9, False))
    return already_seen, late, frames


def test_late_supplement_reusing_earlier_primary_and_static_tail_is_removed():
    primary, duplicate, frames = march_like()
    assert v2.merge_cues([primary.cue], [duplicate.cue]) == [primary.cue, duplicate.cue]
    assert merge_with_evidence([primary], [duplicate], frames, (67, 59)) == [primary.cue]


def test_close_rebound_with_new_ascent_is_retained_even_with_reused_anchor():
    primary, rebound, frames = march_like()
    frames[340].append(tuned.Blob(73.7, 65.3, 8, True))
    frames[341].append(tuned.Blob(73.3, 57.1, 7, True))
    frames[342].append(tuned.Blob(73, 49.5, 6, True))
    assert merge_with_evidence([primary], [rebound], frames, (67, 59)) == [primary.cue, rebound.cue]


def test_same_time_proximity_is_not_enough_without_consumed_pixels():
    primary, supplemental, frames = march_like()
    independent = Evidence(supplemental.cue,
                           ((343, tuned.Blob(78, 43.4, 5, False)), *supplemental.samples[1:]))
    assert merge_with_evidence([primary], [independent], frames, (67, 59)) == [primary.cue, independent.cue]


def test_moving_tail_is_not_discarded_when_upper_footprint_repeats():
    primary, supplemental, frames = march_like()
    frames[349] = [tuned.Blob(69, 77, 9, False)]
    frames[350] = [tuned.Blob(70, 88, 8, False)]
    assert merge_with_evidence([primary], [supplemental], frames, (67, 59)) == [primary.cue, supplemental.cue]


def test_existing_timestamp_merge_and_all_primary_cues_are_unchanged():
    primary, duplicate, frames = march_like()
    near = Evidence(v2.Cue(27.6, 28.2, "sparse_descent"), duplicate.samples)
    next_primary = Evidence(v2.Cue(28.3, 28.5, "tuned_track"), ())
    assert merge_with_evidence([primary, next_primary], [near], frames, (67, 59)) == [primary.cue, next_primary.cue]


def test_evidence_iterators_match_existing_algorithms():
    frames = [[] for _ in range(12)]
    for i, (x, y, a) in enumerate([(49, 71, 10), (51, 64, 13), (55, 57, 15), (58, 48, 15),
                                 (61, 40, 16), (63, 44, 17), (64, 49, 13),
                                 (66, 58, 12), (67, 66, 7), (68, 74, 8)]):
        frames[i].append(tuned.Blob(x, y, a, True))
    rim = (67, 59)
    assert [e.cue for e in primary_evidence(frames, rim, 8)] == [
        v2.Cue(r, t, "tuned_track") for r, t in tuned.find_cues(frames, rim, 8)
    ]
    assert [e.cue for e in supplemental_evidence(frames, rim, 8)] == list(v2.sparse_descents(frames, rim, 8))
