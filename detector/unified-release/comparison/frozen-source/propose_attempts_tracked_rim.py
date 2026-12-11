"""Read-only experiment for post-filtering inherited sparse descents against a tracked rim."""

import argparse
from bisect import bisect_left
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import sys

RUN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RUN / "attempt2/comparison/frozen-source"))
import propose_attempts_fixed_portrait as attempt2

V3 = attempt2.v3
SHAPE = V3.tuned.WIDTH, V3.tuned.HEIGHT
MAX_ANCHOR_GAP = 6
V3_CROSSING_RADIUS = 13


@dataclass(frozen=True)
class RimTrack:
    """Rim centers measured independently in the V3 480×270 sampling geometry."""

    anchors: tuple[tuple[int, float, float], ...]
    error_px: float

    @classmethod
    def from_payload(cls, payload):
        if payload["canonical_size"] != list(SHAPE) or payload["sample_hz"] != V3.tuned.FPS:
            raise ValueError("Rim track must use the V3 sampled scale")
        error = payload["error_px"]
        if not isinstance(error, (int, float)) or not math.isfinite(error) or error < 1:
            raise ValueError("Rim track must include measured coordinate uncertainty")
        anchors = tuple(tuple(anchor) for anchor in payload["anchors"])
        previous = -1
        for index, x, y in anchors:
            if type(index) is not int or index <= previous or not (0 <= x < SHAPE[0] and 0 <= y < SHAPE[1]):
                raise ValueError("Rim anchors must be ordered and inside the sampled frame")
            previous = index
        return cls(anchors, float(error))

    def center(self, frame):
        match = bisect_left(self.anchors, (frame,))
        if match < len(self.anchors) and self.anchors[match][0] == frame:
            _, x, y = self.anchors[match]
            return x, y
        if not 0 < match < len(self.anchors):
            return None
        left, x1, y1 = self.anchors[match - 1]
        right, x2, y2 = self.anchors[match]
        if right - left > MAX_ANCHOR_GAP:
            return None
        fraction = (frame - left) / (right - left)
        return x1 + fraction * (x2 - x1), y1 + fraction * (y2 - y1)


def crossing_clearance(event, track, crop):
    """Return conservative lateral distance from the moving rim, or no proof."""
    before, after = event.samples[1:3]
    before_rim, after_rim = track.center(before[0]), track.center(after[0])
    if before_rim is None or after_rim is None:
        return None
    start_x = before[1].x + crop[0] - before_rim[0]
    end_x = after[1].x + crop[0] - after_rim[0]
    start_y = before[1].y + crop[1] - before_rim[1]
    end_y = after[1].y + crop[1] - after_rim[1]
    margin = track.error_px
    if not start_y < -margin or not end_y > margin:
        return None
    crossing_parts = [(-margin - start_y) / (end_y - start_y), (margin - start_y) / (end_y - start_y)]
    crossings = [start_x + part * (end_x - start_x) for part in crossing_parts]
    low, high = min(crossings), max(crossings)
    return max(0.0, low, -high) - margin


def remove_clear_misses(base, evidence, track, crop):
    vetoes = {(event.cue.review, event.cue.evidence) for event in evidence
              if (clearance := crossing_clearance(event, track, crop)) is not None
              and clearance > V3_CROSSING_RADIUS}
    return [cue for cue in base if cue["proposal_origin"] != "sparse_descent"
            or (cue["time_seconds"], cue["evidence_time_seconds"]) not in vetoes]


def proposals(video, rim, start=0.0, end=None, *, camera="unspecified", track=None):
    base = attempt2.proposals(video, rim, start, end, camera=camera)
    if track is None or start != 0.0 or not any(cue["proposal_origin"] == "sparse_descent" for cue in base):
        return base
    frames, center = V3.v2.observed_frames(video, rim, start, end)
    crop, _ = attempt2.calibrated.canonical_crop(SHAPE, rim)
    evidence = V3.supplemental_evidence(frames, center, start)
    return remove_clear_misses(base, evidence, track, crop)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--rim", nargs=2, type=float, metavar=("X", "Y"), required=True)
    parser.add_argument("--camera", choices=("fixed", "moving", "unspecified"), default="unspecified")
    parser.add_argument("--rim-track", type=Path)
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--end", type=float)
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error("video must exist")
    if not all(0 < coordinate < 1 for coordinate in args.rim):
        parser.error("rim must use fractions in (0, 1)")
    if not math.isfinite(args.start) or args.start < 0 or (
            args.end is not None and (not math.isfinite(args.end) or args.end <= args.start)):
        parser.error("times must satisfy 0 <= start < end")
    with args.video.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    track = None
    if args.rim_track is not None:
        payload = json.loads(args.rim_track.read_text())
        if payload["input_sha256"] != checksum:
            parser.error("rim track applies to a different exact video")
        track = RimTrack.from_payload(payload)
    print(json.dumps({"input_sha256": checksum,
                      "method": "Attempt 2 with optional measured-rim veto of inherited sparse cues",
                      "proposals": proposals(args.video, args.rim, args.start, args.end,
                                             camera=args.camera, track=track)}, indent=2))


if __name__ == "__main__":
    main()
