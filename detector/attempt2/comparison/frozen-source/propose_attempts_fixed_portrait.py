"""Offline near-rim review cues for independently declared fixed portrait footage."""

import argparse
import hashlib
import json
import math
from pathlib import Path

if __package__:
    from . import propose_attempts_calibrated as calibrated
else:
    import propose_attempts_calibrated as calibrated

v3 = calibrated.v3
tuned = v3.tuned
MIN_SUPPORT_PIXELS = 16
MAX_SUPPORT_AREA_RATIO = 2.8


def eligible_shape(video, camera):
    if camera != "fixed":
        return None
    try:
        return calibrated.portrait_shape(*calibrated.display_dimensions(video))
    except ValueError:
        return None


def paired_above_rim(event, frames, rim_y):
    """Corroborate the upper part of a descent before accepting rim/net motion."""
    for frame, anchor in event.samples[:2]:
        if anchor.area < MIN_SUPPORT_PIXELS:
            continue
        for adjacent in (frame - 1, frame + 1):
            if not 0 <= adjacent < len(frames):
                continue
            for point in frames[adjacent]:
                if point.y > rim_y - 2 or point.area < MIN_SUPPORT_PIXELS:
                    continue
                if max(anchor.area, point.area) > MAX_SUPPORT_AREA_RATIO * min(anchor.area, point.area):
                    continue
                displacement = math.hypot(anchor.x - point.x, anchor.y - point.y)
                # The first association is symmetric for observations one sample apart.
                motion_cost = tuned.association_cost(((0, anchor),), point, 1)
                if displacement > v3.FOOTPRINT_RADIUS and motion_cost is not None:
                    return True
    return False


def supplement(base, frames, rim, start):
    primary = list(v3.primary_evidence(frames, rim, start))
    recovered = calibrated.after_background(v3.supplemental_evidence(frames, rim, start))
    return calibrated.add_portrait_descents(base, [
        event for event in recovered if paired_above_rim(event, frames, rim[1])
        and not v3.repeated_evidence(event, primary, frames, rim)
    ])


def proposals(video, rim, start=0.0, end=None, *, camera="unspecified"):
    original = v3.proposals(video, rim, start, end)
    shape = eligible_shape(video, camera)
    if shape is None:
        return original
    frames, crop_rim = calibrated.portrait_observations(video, shape, rim, start, end)
    return supplement(original, frames, crop_rim, start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="Local video file")
    parser.add_argument("--rim", nargs=2, type=float, required=True, metavar=("X", "Y"),
                        help="Rim center as fractions of the displayed frame, from its top left")
    parser.add_argument("--camera", choices=("unspecified", "fixed", "moving"), default="unspecified",
                        help="Use fixed only for independently verified fixed framing throughout the clip")
    parser.add_argument("--start", type=float, default=0.0, help="Start time in video seconds")
    parser.add_argument("--end", type=float, help="End time in video seconds")
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error("video must be an existing local file")
    if not all(0 < coordinate < 1 for coordinate in args.rim):
        parser.error("rim coordinates must be strictly between 0 and 1")
    if not math.isfinite(args.start) or args.start < 0 or (
            args.end is not None and (not math.isfinite(args.end) or args.end <= args.start)):
        parser.error("times must be finite and satisfy 0 <= start < end")
    with args.video.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    shape = eligible_shape(args.video, args.camera)
    print(json.dumps({
        "input_sha256": checksum,
        "method": "exact V3 plus supported fixed-portrait sparse descents" if shape else "exact V3 fallback",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": tuned.PRE_ROLL,
        "calibration": {"rim": args.rim, "camera": args.camera,
                        "canonical_display": shape or (tuned.WIDTH, tuned.HEIGHT),
                        "mode": "v3_plus_fixed_portrait_descents" if shape else "exact_v3"},
        "proposals": proposals(args.video, args.rim, args.start, args.end, camera=args.camera),
    }, indent=2))


if __name__ == "__main__":
    main()
