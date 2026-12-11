"""Development-only review cues from compact rising tracks on fixed portrait video."""
import argparse
from dataclasses import asdict
from hashlib import file_digest
import json
import math
from pathlib import Path
import sys

FROZEN = Path(__file__).resolve().parents[2] / "attempt2/comparison/frozen-source"
sys.dont_write_bytecode = True
sys.path.insert(0, str(FROZEN))
import propose_attempts_fixed_portrait as frozen

CAL = frozen.calibrated
V3 = frozen.v3
TUNED = V3.tuned


def ascent_witness(event, rim_y):
    """Require four adjacent compact points rising from the opening level."""
    samples = event.samples
    for i in range(len(samples) - 3):
        group = samples[i:i+4]
        if group[0][0] < TUNED.BACKGROUND_FRAMES:
            continue
        if any(point.area < frozen.MIN_SUPPORT_PIXELS for _, point in group):
            continue
        if group[0][1].y < rim_y - 2 or group[-1][1].y > rim_y - 4:
            continue
        if all(bn - an == 1 and b.y < a.y
               for (an, a), (bn, b) in zip(group, group[1:])):
            return group
    return ()


def promote(original, frames, rim, start=0.0):
    kept = list(original)
    attempted = []
    for event in V3.primary_evidence(frames, rim, start):
        group = ascent_witness(event, rim[1])
        if not group:
            continue
        cue = event.cue
        nearby = [item for item in kept
                  if abs(cue.evidence - item["evidence_time_seconds"]) <= V3.v2.MERGE_EVIDENCE_SECONDS
                  or abs(cue.review - item["time_seconds"]) <= TUNED.CUE_SEPARATION]
        attempted.append({"cue": asdict(cue),
                          "support": [{"sample": n, **asdict(point)} for n, point in group],
                          "suppressed_by": [(item["time_seconds"], item["evidence_time_seconds"])
                                            for item in nearby]})
        if nearby:
            continue
        kept.append({"time_seconds": cue.review, "evidence_time_seconds": cue.evidence,
                     "proposal_origin": "portrait_compact_ascent",
                     "event_kind": "near_rim_motion", "source": "model", "status": "candidate",
                     "kind": "field_goal", "outcome": "unknown", "points": None, "tag": None})
    return sorted(kept, key=lambda item: (item["time_seconds"], item["evidence_time_seconds"])), attempted


def proposals(video, rim, start=0.0, end=None, *, camera="unspecified"):
    shape = frozen.eligible_shape(video, camera)
    original = V3.proposals(video, rim, start, end)
    if shape is None:
        return original
    frames, crop_rim = CAL.portrait_observations(video, shape, rim, start, end)
    existing = frozen.supplement(original, frames, crop_rim, start)
    revised, _ = promote(existing, frames, crop_rim, start)
    return revised


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="Previously revealed local video")
    parser.add_argument("--rim", nargs=2, type=float, required=True, metavar=("X", "Y"),
                        help="Rim center as fractions of the displayed frame from its top left")
    parser.add_argument("--camera", choices=("unspecified", "fixed", "moving"), default="unspecified",
                        help="Use fixed only for independently verified fixed framing")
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
        checksum = file_digest(stream, "sha256").hexdigest()
    shape = frozen.eligible_shape(args.video, args.camera)
    print(json.dumps({
        "input_sha256": checksum,
        "method": "exact Attempt 2 cues plus supported fixed-portrait compact rises" if shape else "exact V3 fallback",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": TUNED.PRE_ROLL,
        "calibration": {"rim": args.rim, "camera": args.camera,
                        "canonical_display": shape or (TUNED.WIDTH, TUNED.HEIGHT),
                        "mode": "attempt2_plus_fixed_portrait_compact_rises" if shape else "exact_v3"},
        "proposals": proposals(args.video, args.rim, args.start, args.end, camera=args.camera),
    }, indent=2))


if __name__ == "__main__":
    main()
