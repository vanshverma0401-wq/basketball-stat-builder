"""Offline review cues with source-aware supplemental duplicate rejection.

The tuned track and original V2 merge remain intact. Reject a delayed sparse
descent only when it reuses weak upper evidence from a primary track, ends on a
static remnant, and lacks a new linked ascent. Output remains a review cue.
"""

import argparse
from collections import deque
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

if __package__:
    from . import propose_attempts_v2 as v2
else:
    import propose_attempts_v2 as v2

tuned = v2.tuned
REUSE_LOOKBACK_FRAMES = 18
WEAK_AREA = 8
FOOTPRINT_RADIUS = 1.5
MAX_FOOTPRINT_AREA_RATIO = 1.4
STATIC_TAIL_FRAMES = 2


@dataclass(frozen=True)
class Evidence:
    cue: v2.Cue
    samples: tuple[tuple[int, tuned.Blob], ...]


def primary_evidence(frames, rim, start):
    """Replay the frozen tuned logic while retaining the triggering track samples."""
    tracks = []
    emitted = -math.inf
    for n, points in enumerate(frames):
        tracks = [track for track in tracks if n - track[-1][0] <= tuned.TRACK_GAP]
        possible = [(cost, ti, pi) for ti, track in enumerate(tracks) for pi, blob in enumerate(points)
                    if (cost := tuned.association_cost(track, blob, n)) is not None]
        used_tracks, used_points = set(), set()
        for _, ti, pi in sorted(possible):
            if ti in used_tracks or pi in used_points:
                continue
            track = tracks[ti]
            track.append((n, points[pi]))
            used_tracks.add(ti)
            used_points.add(pi)
            at = start + n / tuned.FPS
            if at - emitted >= tuned.CUE_SEPARATION and tuned.qualify(track, rim):
                lead = max(track[0][0], n - tuned.FPS)
                review = max(start, start + lead / tuned.FPS - tuned.PRE_ROLL)
                emitted = at
                yield Evidence(v2.Cue(round(review, 3), round(at, 3), "tuned_track"), tuple(track))
        tracks.extend(deque([(n, blob)], maxlen=12) for pi, blob in enumerate(points) if pi not in used_points)


def supplemental_evidence(frames, rim, start):
    """Replay V2 sparse approach selection and retain its four direct observations."""
    rx, ry = rim
    upper, lower = deque(), deque()
    emitted = -math.inf
    for n, blobs in enumerate(frames):
        for history in (upper, lower):
            while history and n - history[0][0] > 3 * v2.MAX_GAP:
                history.popleft()
        best = None
        for blob in blobs:
            if not (abs(blob.x - rx) <= 18 and ry + 7 <= blob.y <= ry + 23):
                continue
            last = (n, blob)
            for after in v2.recent(lower, n):
                if not v2.descending(after, last, 3):
                    continue
                for before in v2.recent(upper, after[0]):
                    if not (abs(before[1].x - rx) <= 28 and ry - 34 <= before[1].y <= ry - 2):
                        continue
                    if not (v2.descending(before, after, 5) and v2.reaches_rim(before, after, rim)):
                        continue
                    for first in v2.recent(upper, before[0]):
                        if first[1].y <= ry - 11 and v2.descending(first, before, 4):
                            if best is None or first[0] < best[0][0]:
                                best = (first, before, after, last)
        at = start + n / tuned.FPS
        if best is not None and at - emitted >= tuned.CUE_SEPARATION:
            emitted = at
            review = max(start, start + best[0][0] / tuned.FPS - tuned.PRE_ROLL)
            cue = v2.Cue(round(review, 3), round(at, 3), "sparse_descent")
            yield Evidence(cue, best)
        upper.extend((n, b) for b in blobs if abs(b.x - rx) <= 52 and ry - 58 <= b.y <= ry - 2)
        lower.extend((n, b) for b in blobs if abs(b.x - rx) <= 18 and ry + 3 <= b.y <= ry + 16)


def same_footprint(one, another):
    return (math.hypot(one.x - another.x, one.y - another.y) <= FOOTPRINT_RADIUS
            and max(one.area, another.area) <= MAX_FOOTPRINT_AREA_RATIO * min(one.area, another.area))


def static_remainder(candidate, frames):
    n, last = candidate.samples[-1]
    later = frames[n + 1:n + 1 + STATIC_TAIL_FRAMES]
    return (len(later) == STATIC_TAIL_FRAMES
            and all(any(same_footprint(last, point) for point in points) for points in later))


def independent_rise(anchor, frames, rim_y, after):
    """Look for a distinct ascending chain from below the rim into the reused area."""
    def search(chain):
        index, point = chain[0]
        if len(chain) == 4:
            consecutive = sum(b[0] - a[0] == 1 for a, b in zip(chain, chain[1:]))
            return consecutive >= 2 and point.y >= rim_y + 3
        for n in range(max(after + 1, index - 2), index):
            for lower in frames[n]:
                if lower.y - point.y < 3 or abs(lower.x - point.x) > 10 * (index - n):
                    continue
                if tuned.association_cost(((n, lower),), point, index) is not None:
                    if search(((n, lower), *chain)):
                        return True
        return False

    return search((anchor,))


def repeated_evidence(candidate, primary, frames, rim):
    first = candidate.samples[0]
    if first[1].area > WEAK_AREA or not static_remainder(candidate, frames):
        return False
    for selected in primary:
        if not selected.samples or selected.samples[-1][0] >= first[0]:
            continue
        reused = any(0 < first[0] - n <= REUSE_LOOKBACK_FRAMES
                     and b.area <= WEAK_AREA and same_footprint(b, first[1])
                     for n, b in selected.samples)
        if reused and not independent_rise(first, frames, rim[1], selected.samples[-1][0]):
            return True
    return False


def merge_with_evidence(primary, supplemental, frames, rim):
    # Keep V2's selection first. Veto suppressed evidence without resurrecting other candidates.
    old_merge = v2.merge_cues([e.cue for e in primary], [e.cue for e in supplemental])
    vetoes = {e.cue for e in supplemental if e.cue in old_merge and repeated_evidence(e, primary, frames, rim)}
    return [cue for cue in old_merge if cue not in vetoes]


def proposals(video, rim, start=0.0, end=None):
    frames, crop_rim = v2.observed_frames(video, rim, start, end)
    primary = list(primary_evidence(frames, crop_rim, start))
    recovered = list(supplemental_evidence(frames, crop_rim, start))
    return [
        {"time_seconds": cue.review, "evidence_time_seconds": cue.evidence,
         "proposal_origin": cue.origin, "event_kind": "near_rim_motion", "source": "model",
         "status": "candidate", "kind": "field_goal", "outcome": "unknown", "points": None, "tag": None}
        for cue in merge_with_evidence(primary, recovered, frames, crop_rim)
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
        "method": "tuned compact tracks plus sparse descent with source-aware evidence reuse veto",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": tuned.PRE_ROLL,
        "proposals": proposals(args.video, args.rim, args.start, args.end),
    }, indent=2))


if __name__ == "__main__":
    main()
