"""Offline review cues from the tuned tracker plus a sparse descending approach.

A supplemental cue needs compact moving observations both above and below
the projected rim plane. It does not identify an actual release or outcome.
"""

import argparse
from collections import deque
from dataclasses import dataclass
import hashlib
from itertools import chain, islice
import json
import math
from pathlib import Path

if __package__:
    from . import propose_attempts_tuned as tuned
else:
    import propose_attempts_tuned as tuned

MAX_GAP = 3
MERGE_EVIDENCE_SECONDS = 0.85


@dataclass(frozen=True)
class Cue:
    review: float
    evidence: float
    origin: str


def descending(before, after, minimum_drop):
    first_frame, first = before
    last_frame, last = after
    steps = last_frame - first_frame
    if not 1 <= steps <= MAX_GAP:
        return False
    dy = last.y - first.y
    dx = abs(last.x - first.x)
    return minimum_drop <= dy <= 24 * steps and dx <= 15 * steps


def reaches_rim(before, after, rim):
    _, first = before
    _, last = after
    rx, ry = rim
    fraction = (ry - first.y) / (last.y - first.y)
    return abs(first.x + fraction * (last.x - first.x) - rx) <= 13


def recent(history, before):
    return (entry for entry in history if 0 < before - entry[0] <= MAX_GAP)


def sparse_descents(frames, rim, start):
    """Require flight above the rim and continued descent below, allowing one short gap."""
    rx, ry = rim
    upper = deque()
    lower = deque()
    emitted = -math.inf
    for n, blobs in enumerate(frames):
        # Store enough history for above, through and below observations.
        for history in (upper, lower):
            while history and n - history[0][0] > 3 * MAX_GAP:
                history.popleft()
        best = None
        for blob in blobs:
            # Net movement can appear close to the rim, but can't supply the upper path.
            if not (abs(blob.x - rx) <= 18 and ry + 7 <= blob.y <= ry + 23):
                continue
            last = (n, blob)
            for after in recent(lower, n):
                if not descending(after, last, 3):
                    continue
                for before in recent(upper, after[0]):
                    if not (abs(before[1].x - rx) <= 28 and ry - 34 <= before[1].y <= ry - 2):
                        continue
                    if not (descending(before, after, 5) and reaches_rim(before, after, rim)):
                        continue
                    for first in recent(upper, before[0]):
                        if first[1].y <= ry - 11 and descending(first, before, 4):
                            # Select the oldest directly supported observation for a review pre-roll.
                            if best is None or first[0] < best:
                                best = first[0]
        at = start + n / tuned.FPS
        if best is not None and at - emitted >= tuned.CUE_SEPARATION:
            emitted = at
            review = max(start, start + best / tuned.FPS - tuned.PRE_ROLL)
            yield Cue(round(review, 3), round(at, 3), "sparse_descent")
        upper.extend((n, b) for b in blobs if abs(b.x - rx) <= 52 and ry - 58 <= b.y <= ry - 2)
        lower.extend((n, b) for b in blobs if abs(b.x - rx) <= 18 and ry + 3 <= b.y <= ry + 16)


def merge_cues(primary, supplemental):
    """Prefer already selected tuned cues when both paths see the same motion."""
    kept = list(primary)
    for candidate in supplemental:
        if any(abs(candidate.evidence - item.evidence) <= MERGE_EVIDENCE_SECONDS
               or abs(candidate.review - item.review) <= 0.7 for item in kept):
            continue
        kept.append(candidate)
    return sorted(kept, key=lambda cue: (cue.review, cue.evidence))


def observed_frames(video, rim, start, end):
    x, y = rim
    w, h = tuned.WIDTH, tuned.HEIGHT
    left, right = max(0, round((x - 0.14) * w)), min(w, round((x + 0.14) * w))
    top, bottom = max(0, round((y - 0.22) * h)), min(h, round((y + 0.075) * h))
    width, height = right - left, bottom - top
    frames = tuned.near_rim_frames(video, start, end, (left, top, width, height))
    warmup = list(islice(frames, tuned.BACKGROUND_FRAMES))
    crop_rim = (x * w - left, y * h - top)
    if not warmup:
        return [], crop_rim
    baseline = bytes(sorted(channel)[len(warmup) // 2] for channel in zip(*warmup))
    observations = []
    previous = baseline
    for frame in chain(warmup, frames):
        observations.append(list(tuned.moving_components(frame, previous, baseline, width, height)))
        previous = frame
    return observations, crop_rim


def proposals(video, rim, start=0.0, end=None):
    frames, crop_rim = observed_frames(video, rim, start, end)
    primary = [Cue(review, evidence, "tuned_track")
               for review, evidence in tuned.find_cues(frames, crop_rim, start)]
    recovered = sparse_descents(frames, crop_rim, start)
    return [
        {"time_seconds": cue.review, "evidence_time_seconds": cue.evidence,
         "proposal_origin": cue.origin, "event_kind": "near_rim_motion", "source": "model",
         "status": "candidate", "kind": "field_goal", "outcome": "unknown", "points": None, "tag": None}
        for cue in merge_cues(primary, recovered)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="Local video file")
    parser.add_argument("--rim", nargs=2, type=float, required=True, metavar=("X", "Y"),
                        help="Rim center as fractions of the visible frame, measured from top left")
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
    print(json.dumps({
        "input_sha256": checksum,
        "method": "tuned compact tracks plus sparse descending rim approach",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": tuned.PRE_ROLL,
        "proposals": proposals(args.video, args.rim, args.start, args.end),
    }, indent=2))


if __name__ == "__main__":
    main()
