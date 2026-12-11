"""Preserve frozen cues and look for a distinct incoming arc in fixed portraits."""

import argparse
from collections import deque
import hashlib
from itertools import chain, islice, pairwise
import json
import math
from pathlib import Path
from statistics import median
import sys

sys.dont_write_bytecode = True
RUN = next(parent for parent in Path(__file__).resolve().parents
           if (parent / "unified-release/comparison/frozen-source").is_dir())
BASELINE = RUN / "unified-release/comparison/frozen-source"
sys.path.insert(0, str(BASELINE))
import propose_attempts_fixed_ascent as baseline
import propose_attempts_tracked_rim as moving

CAL = baseline.CAL
TUNED = baseline.TUNED


def observations(video, shape, rim):
    width, height = shape
    top = max(0, round(rim[1] * height - 110))
    bottom = min(height, round(rim[1] * height + 40))
    decoded = CAL.portrait_frames(video, shape, (0, top, width, bottom - top), 0, None)
    warmup = list(islice(decoded, TUNED.BACKGROUND_FRAMES))
    if not warmup:
        return
    background = bytes(sorted(pixels)[len(warmup) // 2] for pixels in zip(*warmup))
    previous = background
    for frame in chain(warmup, decoded):
        points = TUNED.moving_components(frame, previous, background, width, bottom - top)
        yield [(point.x, point.y + top, point.area) for point in points if point.area >= 24]
        previous = frame


def link_cost(track, observed, frame):
    index, x, y, area = track[-1]
    next_x, next_y, next_area = observed
    gap = frame - index
    dx, dy = next_x - x, next_y - y
    distance = math.hypot(dx, dy)
    ratio = max(area, next_area) / min(area, next_area)
    if distance > 29 * gap or ratio > 2.5:
        return None
    if len(track) == 1:
        return distance + 3 * math.log(ratio)
    before, old_x, old_y, _ = track[-2]
    step = gap / (index - before)
    error = math.hypot(dx - (x - old_x) * step, dy - (y - old_y) * step)
    if error > 4 + 6 * gap:
        return None
    return error + distance / 5 + 3 * math.log(ratio)


def smooth_shallow_arc(flight, direction):
    """Require continued horizontal motion and downward acceleration on a flatter arc."""
    velocities = []
    for a, b in pairwise(flight):
        gap = b[0] - a[0]
        velocities.append(((a[0] + b[0]) / 2, direction * (b[1] - a[1]) / gap, (b[2] - a[2]) / gap))
    before_contact = [x for _, x, _ in velocities[:-1]]
    typical_speed = median(before_contact)
    # The final silhouette can partly overlap the rim, which distorts its centroid.
    if (typical_speed <= 0 or not 0 < velocities[-1][1] <= 1.5 * typical_speed
            or any(not 0.6 * typical_speed <= x <= 1.5 * typical_speed for x in before_contact)):
        return False
    acceleration = [(b[2] - a[2]) / (b[0] - a[0]) for a, b in pairwise(velocities)]
    return sum(0.75 <= y <= 5.5 for y in acceleration) >= len(acceleration) - 1


def incoming_arc(track, rim):
    """Require an approach rising from the side, turning high, and arriving at the hoop."""
    rim_x, rim_y = rim
    end, end_x, end_y, _ = track[-1]
    if end < TUNED.BACKGROUND_FRAMES or abs(end_x - rim_x) > 23 or not rim_y - 9 <= end_y <= rim_y + 12:
        return ()
    points = tuple(track)
    for i in range(len(points) - 7):
        flight = points[i:]
        begin, first_x, first_y, _ = flight[0]
        if (begin < 2 or not 7 <= end - begin <= 26 or len(flight) * 3 < (end - begin + 1) * 2
                or abs(first_x - rim_x) < 61 or first_y < rim_y - 70 or abs(end_x - first_x) < 49):
            continue
        peak = min(range(len(flight)), key=lambda j: flight[j][2])
        peak_y = flight[peak][2]
        clearance = rim_y - peak_y
        if not 3 <= peak <= len(flight) - 4 or clearance < 18 or first_y - peak_y < 12:
            continue
        direction = 1 if first_x < rim_x else -1
        if clearance < 30:
            if not smooth_shallow_arc(flight, direction):
                continue
        elif end - begin < 8:
            continue
        steps = [(direction * (b[1] - a[1]), b[2] - a[2]) for a, b in pairwise(flight)]
        if (any(dx < -2.5 for dx, _ in steps)
                or sum(dy <= -1 for _, dy in steps[:peak]) < 3
                or sum(dy >= 2 for _, dy in steps[peak:]) < 3
                or any(dy > 3 for _, dy in steps[:peak])
                or any(dy < -3 for _, dy in steps[peak:])):
            continue
        return flight
    return ()


def find_flights(frames, rim):
    tracks = []
    for n, points in enumerate(frames):
        tracks = [track for track in tracks if n - track[-1][0] <= 3]
        links = [(cost, ti, pi) for ti, track in enumerate(tracks) for pi, point in enumerate(points)
                 if (cost := link_cost(track, point, n)) is not None]
        used_tracks, used_points = set(), set()
        for _, ti, pi in sorted(links):
            if ti in used_tracks or pi in used_points:
                continue
            track = tracks[ti]
            track.append((n, *points[pi]))
            used_tracks.add(ti)
            used_points.add(pi)
            flight = incoming_arc(track, rim)
            if flight:
                yield flight
        tracks.extend(deque([(n, *point)], maxlen=27)
                      for pi, point in enumerate(points) if pi not in used_points)


def supplement(cues, frames, rim):
    kept = list(cues)
    for flight in find_flights(frames, rim):
        begin = flight[0][0] / TUNED.FPS
        evidence = flight[-1][0] / TUNED.FPS
        review = round(max(0.0, begin - TUNED.PRE_ROLL), 3)
        if any(begin - 0.32 <= cue["evidence_time_seconds"] <= evidence + 0.85
               or abs(review - cue["time_seconds"]) <= TUNED.CUE_SEPARATION for cue in kept):
            continue
        kept.append({
            "time_seconds": review, "evidence_time_seconds": round(evidence, 3),
            "proposal_origin": "portrait_incoming_arc", "event_kind": "near_rim_motion",
            "source": "model", "status": "candidate", "kind": "field_goal",
            "outcome": "unknown", "points": None, "tag": None,
        })
    return sorted(kept, key=lambda cue: (cue["time_seconds"], cue["evidence_time_seconds"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--camera", choices=("fixed", "moving"), required=True)
    parser.add_argument("--rim", nargs=2, type=float, required=True)
    parser.add_argument("--rim-track", type=Path)
    args = parser.parse_args()
    if not args.video.is_file() or not all(math.isfinite(n) and 0 < n < 1 for n in args.rim):
        parser.error("Expected a local video and normalized coordinates.")
    with args.video.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if args.camera == "fixed":
        shape = baseline.frozen.eligible_shape(args.video, "fixed")
        if shape is None or args.rim_track is not None:
            parser.error("Fixed camera review requires square-pixel portrait video without a rim track.")
        current = baseline.proposals(args.video, args.rim, camera="fixed")
        center = tuple(size * coord for size, coord in zip(shape, args.rim))
        cues = supplement(current, observations(args.video, shape, args.rim), center)
    else:
        if args.rim_track is None:
            parser.error("The moving control requires a frozen independent hoop track.")
        measured = json.loads(args.rim_track.read_text())
        if measured["input_sha256"] != digest:
            parser.error("The track belongs to a different clip.")
        cues = moving.proposals(args.video, args.rim, camera="moving", track=moving.RimTrack.from_payload(measured))
    print(json.dumps({"input_sha256": digest, "camera": args.camera, "proposals": cues}, indent=2))


if __name__ == "__main__":
    main()
