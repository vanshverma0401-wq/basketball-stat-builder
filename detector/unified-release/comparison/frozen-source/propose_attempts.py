"""Find experimental review cues near a marked hoop in stationary footage.

This color and motion heuristic was developed for a visible dark red ball and a fixed camera.
It finds near-rim motion in a short track. Its markers are estimates for review,
and it does not classify outcomes or infer two versus three points.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

WIDTH = 480
HEIGHT = 270
FPS = 12
PRE_ROLL = 0.45
MIN_INTERVAL = 1.65


def near_rim_frames(video, start, end, crop):
    left, top, width, height = crop
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", str(start),
               "-i", str(video)]
    if end is not None:
        command.extend(["-t", str(end - start)])
    command.extend(["-an", "-sn", "-dn", "-vf",
                    f"fps={FPS},scale={WIDTH}:{HEIGHT},crop={width}:{height}:{left}:{top}",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    frame_bytes = width * height * 3
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            assert process.stdout is not None
            while image := process.stdout.read(frame_bytes):
                if len(image) != frame_bytes:
                    raise RuntimeError("Incomplete decoded frame")
                yield image
        finally:
            process.stdout.close()
            if process.poll() is None:
                # A consumer that stops early closes the pipe and lets FFmpeg exit.
                process.wait()
        if process.returncode != 0:
            raise RuntimeError("FFmpeg could not decode the requested video interval")


def candidate_components(frame, previous, width, height):
    """Return centroids of small connected areas with moving reddish pixels."""
    motion = set()
    for offset in range(0, len(frame), 3):
        red, green, blue = frame[offset:offset + 3]
        if red < green + 18 or red < blue + 9 or blue < green - 8 or not 45 <= red <= 190:
            continue
        if sum(abs(frame[offset + k] - previous[offset + k]) for k in range(3)) >= 44:
            motion.add(offset // 3)
    while motion:
        pixel = motion.pop()
        pending = [pixel]
        xs, ys = [], []
        while pending:
            pixel = pending.pop()
            y, x = divmod(pixel, width)
            xs.append(x)
            ys.append(y)
            neighbours = (pixel - width if y else None,
                          pixel + width if y < height - 1 else None,
                          pixel - 1 if x else None,
                          pixel + 1 if x < width - 1 else None)
            for neighbour in neighbours:
                if neighbour in motion:
                    motion.remove(neighbour)
                    pending.append(neighbour)
        area = len(xs)
        if 6 <= area <= 150 and max(xs) - min(xs) <= 16 and max(ys) - min(ys) <= 16:
            yield sum(xs) / area, sum(ys) / area


def hoop_cues(frames, width, height, rim, start):
    """Confirm a cue after consecutive, spatially coherent near-rim movement."""
    previous = None
    detections = []
    latest_cue = -math.inf
    for index, frame in enumerate(frames):
        if previous is None:
            previous = frame
            continue
        at = start + index / FPS
        points = list(candidate_components(frame, previous, width, height))
        previous = frame
        detections = [(i, x, y) for i, x, y in detections if index - i <= 3]
        hit = None
        for x, y in points:
            # Require a small moving blob to reach the space immediately
            # above the rim. This rejects most dribbles and foreground motion.
            if abs(x - rim[0]) > 10 or not 2 <= rim[1] - y <= 17:
                continue
            for i, former_x, former_y in detections:
                distance = math.hypot(x - former_x, y - former_y)
                if 2 <= distance <= 26:
                    hit = start + i / FPS
                    break
            if hit is not None:
                break
        detections.extend((index, x, y) for x, y in points)
        if hit is not None and at - latest_cue >= MIN_INTERVAL:
            latest_cue = at
            yield round(max(start, hit - PRE_ROLL), 3), round(at, 3)


def proposals(video, rim, start=0.0, end=None):
    # Include the top of the backboard and a small area below the rim. The ROI
    # is deliberately tight to exclude most motion from players and dribbles.
    x, y = rim
    left, right = max(0, round((x - .052) * WIDTH)), min(WIDTH, round((x + .052) * WIDTH))
    top, bottom = max(0, round((y - .115) * HEIGHT)), min(HEIGHT, round((y + .022) * HEIGHT))
    roi = (left, top, right - left, bottom - top)
    frames = near_rim_frames(video, start, end, roi)
    crop_rim = (x * WIDTH - left, y * HEIGHT - top)
    return [
        {"time_seconds": cue, "evidence_time_seconds": evidence,
         "event_kind": "near_rim_motion", "source": "model",
         "status": "candidate", "kind": "field_goal", "outcome": "unknown",
         "points": None, "tag": None}
        for cue, evidence in hoop_cues(frames, roi[2], roi[3], crop_rim, start)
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
        input_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    results = proposals(args.video, args.rim, args.start, args.end)
    print(json.dumps({
        "input_sha256": input_sha256,
        "method": "fixed-hoop color and motion heuristic",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": PRE_ROLL,
        "proposals": results,
    }, indent=2))


if __name__ == "__main__":
    main()
