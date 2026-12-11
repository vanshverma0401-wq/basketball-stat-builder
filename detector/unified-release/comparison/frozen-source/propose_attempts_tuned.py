"""Experimental near-rim review cues from compact moving objects and short trajectories.

Use stationary footage and one manually marked rim. The JSON contains candidate
review markers only. Release time, scoring outcome, and shot value aren't inferred.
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
    from .propose_attempts import FPS, HEIGHT, WIDTH, near_rim_frames
else:
    from propose_attempts import FPS, HEIGHT, WIDTH, near_rim_frames

BACKGROUND_FRAMES = 18
TRACK_GAP = 3
PRE_ROLL = 0.24
CUE_SEPARATION = 1.10


@dataclass(frozen=True)
class Blob:
    x: float
    y: float
    area: int
    warm: bool


def moving_components(frame, previous, background, width, height):
    """Group ball-color or dark silhouettes before rejecting wide moving objects."""
    foreground = set()
    moved = set()
    warm_pixels = set()
    for pixel in range(width * height):
        offset = pixel * 3
        r, g, b = frame[offset:offset + 3]
        br, bg, bb = background[offset:offset + 3]
        if abs(r - br) + abs(g - bg) + abs(b - bb) < 51:
            continue
        warm = r >= g + 16 and r >= b + 15 and 34 <= r <= 218
        darkening = (br + bg + bb) - (r + g + b)
        silhouette = darkening >= 100 and max(r, g, b) <= 161 and max(r, g, b) - min(r, g, b) < 36
        if not (warm or silhouette):
            continue
        foreground.add(pixel)
        if warm:
            warm_pixels.add(pixel)
        pr, pg, pb = previous[offset:offset + 3]
        if abs(r - pr) + abs(g - pg) + abs(b - pb) >= 30:
            moved.add(pixel)

    while foreground:
        pixels = [foreground.pop()]
        for pixel in pixels:
            y, x = divmod(pixel, width)
            for neighbour in (pixel - width if y else None,
                              pixel + width if y < height - 1 else None,
                              pixel - 1 if x else None,
                              pixel + 1 if x < width - 1 else None):
                if neighbour in foreground:
                    foreground.remove(neighbour)
                    pixels.append(neighbour)
        area = len(pixels)
        if not 4 <= area <= 220 or len(moved.intersection(pixels)) < max(2, area * 0.2):
            continue
        ys, xs = zip(*(divmod(pixel, width) for pixel in pixels))
        wide, tall = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if max(wide, tall) > 19 or max(wide, tall) > 2.8 * min(wide, tall):
            continue
        if area < 0.32 * wide * tall:
            continue
        yield Blob(sum(xs) / area, sum(ys) / area, area, len(warm_pixels.intersection(pixels)) >= area / 2)


def association_cost(track, blob, frame):
    index, last = track[-1]
    elapsed = frame - index
    dx, dy = blob.x - last.x, blob.y - last.y
    distance = math.hypot(dx, dy)
    scale_change = max(blob.area, last.area) / min(blob.area, last.area)
    if distance > 15 * elapsed or scale_change > 4.5:
        return None
    if len(track) == 1:
        return distance + math.log(scale_change) * 2
    previous, former = track[-2]
    ratio = elapsed / (index - previous)
    error = math.hypot(dx - (last.x - former.x) * ratio, dy - (last.y - former.y) * ratio)
    if error > 8 + elapsed * 3:
        return None
    return error + distance * 0.2 + math.log(scale_change) * 2


def qualify(track, rim):
    if len(track) < 4:
        return False
    positions = [blob for _, blob in track]
    rim_x, rim_y = rim
    near = [blob for blob in positions if abs(blob.x - rim_x) <= 20 and rim_y - 29 <= blob.y <= rim_y + 4]
    if len(near) < 2 or min(blob.y for blob in near) >= rim_y - 3:
        return False
    highest = min(range(len(positions)), key=lambda i: positions[i].y)
    peak_y = positions[highest].y
    climbs = positions[0].y - peak_y >= 5
    falls = positions[-1].y - peak_y >= 5
    if not (climbs or falls):
        return False
    shape_changes = sum(max(first.area, second.area) > 2.8 * min(first.area, second.area)
                        for first, second in zip(positions, positions[1:]))
    if shape_changes > 1:
        return False
    # The dark-mask path is noisier in backlit scenes, so require an extra hit.
    return any(blob.warm for blob in near) or len(positions) >= 5


def find_cues(frames, rim, start):
    """Link distinct observations to predict motion instead of pairing any two blobs."""
    tracks = []
    emitted = -math.inf
    for frame_index, point_list in enumerate(frames):
        points = list(point_list)
        tracks = [track for track in tracks if frame_index - track[-1][0] <= TRACK_GAP]
        possible = []
        for track_index, track in enumerate(tracks):
            for point_index, blob in enumerate(points):
                cost = association_cost(track, blob, frame_index)
                if cost is not None:
                    possible.append((cost, track_index, point_index))
        linked_tracks, linked_points = set(), set()
        for _, track_index, point_index in sorted(possible):
            if track_index in linked_tracks or point_index in linked_points:
                continue
            track = tracks[track_index]
            track.append((frame_index, points[point_index]))
            linked_tracks.add(track_index)
            linked_points.add(point_index)

            at = start + frame_index / FPS
            if at - emitted >= CUE_SEPARATION and qualify(track, rim):
                # Old track fragments can't move the marker far back into setup or dribbling.
                lead_frame = max(track[0][0], frame_index - FPS)
                review = max(start, start + lead_frame / FPS - PRE_ROLL)
                emitted = at
                yield round(review, 3), round(at, 3)
        tracks.extend(deque([(frame_index, blob)], maxlen=12)
                      for point_index, blob in enumerate(points) if point_index not in linked_points)


def proposals(video, rim, start=0.0, end=None):
    x, y = rim
    left, right = max(0, round((x - 0.14) * WIDTH)), min(WIDTH, round((x + 0.14) * WIDTH))
    top, bottom = max(0, round((y - 0.22) * HEIGHT)), min(HEIGHT, round((y + 0.075) * HEIGHT))
    width, height = right - left, bottom - top
    frames = near_rim_frames(video, start, end, (left, top, width, height))
    warmup = list(islice(frames, BACKGROUND_FRAMES))
    if not warmup:
        return []
    background = bytes(sorted(channel)[len(warmup) // 2] for channel in zip(*warmup))

    def observed():
        previous = background
        for frame in chain(warmup, frames):
            yield moving_components(frame, previous, background, width, height)
            previous = frame

    crop_rim = (x * WIDTH - left, y * HEIGHT - top)
    return [
        {"time_seconds": cue, "evidence_time_seconds": evidence,
         "event_kind": "near_rim_motion", "source": "model",
         "status": "candidate", "kind": "field_goal", "outcome": "unknown",
         "points": None, "tag": None}
        for cue, evidence in find_cues(observed(), crop_rim, start)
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
        "method": "fixed-hoop compact moving object tracks",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": PRE_ROLL,
        "proposals": proposals(args.video, args.rim, args.start, args.end),
    }, indent=2))


if __name__ == "__main__":
    main()
