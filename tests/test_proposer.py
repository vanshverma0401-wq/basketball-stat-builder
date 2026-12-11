from scripts.propose_attempts_tuned import Blob, find_cues, moving_components


def support(speed=1):
    return tuple((i, Blob(54 - i * 3 * speed, y, 14, True)) for i, y in enumerate(
        [66, 59, 54, 51, 50, 51, 54, 58, 64]
    ))


def test_tracks_one_arc_and_keeps_review_time_before_evidence():
    timeline = [[blob] for _, blob in support()]
    cues = list(find_cues(timeline, rim=(35, 66), start=4.0))
    assert len(cues) == 1
    review, evidence = cues[0]
    assert 4.0 <= review < evidence <= 4.7


def test_rejects_isolated_near_rim_motion_and_low_dribbles():
    timeline = [[] for _ in range(18)]
    timeline[1] = [Blob(36, 59, 12, True)]
    timeline[2] = [Blob(43, 56, 12, True)]
    for i, y in enumerate((80, 85, 91, 87, 80, 78), start=7):
        timeline[i] = [Blob(35 + i, y, 18, True)]
    assert not list(find_cues(timeline, rim=(35, 66), start=0.0))


def test_short_occlusion_can_rejoin_a_coherent_arc():
    timeline = [[blob] for _, blob in support()]
    timeline[4] = []
    assert len(list(find_cues(timeline, rim=(35, 66), start=0.0))) == 1


def test_motion_mask_ignores_static_color_and_accepts_ball_silhouette():
    width = height = 24
    background = bytes([176, 177, 174] * (width * height))
    static = bytearray(background)
    dark = bytearray(background)
    for row in range(8, 12):
        for col in range(9, 13):
            p = (row * width + col) * 3
            static[p:p + 3] = [151, 78, 65]
            dark[p:p + 3] = [78, 80, 83]
    assert list(moving_components(static, static, static, width, height)) == []
    blobs = list(moving_components(dark, background, background, width, height))
    assert blobs == [Blob(10.5, 9.5, 16, False)]
