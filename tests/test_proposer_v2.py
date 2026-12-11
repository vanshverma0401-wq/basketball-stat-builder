from scripts.propose_attempts_tuned import Blob
from scripts.propose_attempts_v2 import Cue, merge_cues, sparse_descents


def detections(*observations):
    timeline = [[] for _ in range(max(n for n, *_ in observations) + 1)]
    for n, x, y, area in observations:
        timeline[n].append(Blob(x, y, area, False))
    return timeline


def test_steep_descent_recovers_ball_fragments_near_rim():
    # Causal shape from dusk: fast diagonal descent and strong apparent area loss.
    frames = detections((0, 21, 5.3, 113), (1, 30.9, 13, 105), (2, 44.7, 27.3, 92),
                        (3, 53.5, 39.1, 74), (4, 67.3, 59.3, 32),
                        (5, 71.2, 67.3, 6), (6, 77.5, 77.7, 6))
    cues = list(sparse_descents(frames, (67.16, 59.76), 10))
    assert cues == [Cue(10.0, 10.5, "sparse_descent")]


def test_brief_backboard_occlusion_uses_direct_observations_on_each_side():
    # Causal shape from indoor: a short gap overlaps the low-contrast glass.
    centers = ((2, 62.9, 41.8, 11), (5, 64.8, 47.4, 5), (8, 65.3, 66.1, 11), (9, 62.35, 70.35, 26))
    assert list(sparse_descents(detections(*centers), (66.96, 59.7), 2)) == [
        Cue(2.0, 2.75, "sparse_descent")
    ]
    too_long = (*centers[:2], (9, 65.3, 66.1, 11), (10, 62.35, 70.35, 26))
    assert not list(sparse_descents(detections(*too_long), (66.96, 59.7), 0))


def test_outside_rim_miss_is_preserved_by_original_path_only():
    outside = detections((0, 82, 37, 15), (1, 83, 47, 14), (2, 84, 66, 15), (3, 87, 70, 14))
    supplemental = sparse_descents(outside, (60, 60), 5)
    miss_cue = Cue(5.3, 5.8, "tuned_track")
    assert merge_cues([miss_cue], supplemental) == [miss_cue]


def test_net_motion_and_under_rim_dribble_cannot_supply_upper_path():
    net = detections((0, 59, 59, 6), (1, 61, 65, 7), (2, 59, 69, 10), (3, 60, 75, 5))
    dribbles = detections((0, 55, 73, 13), (1, 59, 80, 12), (2, 61, 90, 14),
                          (3, 61, 80, 12), (4, 58, 73, 13), (5, 59, 81, 16))
    assert not list(sparse_descents(net, (60, 60), 0))
    assert not list(sparse_descents(dribbles, (60, 60), 0))


def test_one_upper_blob_and_unrelated_wall_motion_do_not_make_a_path():
    one_upper = detections((0, 59, 41, 13), (1, 90, 52, 13), (2, 62, 65, 13), (3, 61, 71, 13))
    assert not list(sparse_descents(one_upper, (60, 60), 0))


def test_duplicate_suppression_keeps_original_cue_and_distinct_attempt():
    existing = Cue(5.0, 5.55, "tuned_track")
    same_attempt = Cue(5.1, 5.93, "sparse_descent")
    same_attempt_late_evidence = Cue(5.4, 6.6, "sparse_descent")
    distinct = Cue(7.1, 7.7, "sparse_descent")
    assert merge_cues([existing], [same_attempt, same_attempt_late_evidence, distinct]) == [existing, distinct]
