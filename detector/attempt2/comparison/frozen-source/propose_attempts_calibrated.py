"""Offline V3 proposals with aspect-preserving portrait geometry.

V3 cues are preserved. For square-pixel portrait inputs, add distinct sparse
descents found after background warmup with an aspect-preserving 270-pixel
short side. The caller supplies the fixed rim in displayed-video coordinates.
"""

import argparse
import hashlib
from itertools import chain, islice
import json
import math
from pathlib import Path
import subprocess

if __package__:
    from . import propose_attempts_v3 as v3
else:
    import propose_attempts_v3 as v3

tuned = v3.tuned


def portrait_shape(width, height):
    if height <= width:
        return None
    short = tuned.HEIGHT
    return short, round(short * height / width)


def display_dimensions(video):
    result = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,sample_aspect_ratio:stream_side_data=rotation",
        "-of", "json", str(video)], text=True)
    stream = json.loads(result)["streams"][0]
    width, height = stream["width"], stream["height"]
    sar = stream.get("sample_aspect_ratio", "1:1")
    if sar not in ("1:1", "N/A", "0:1"):
        raise ValueError("Portrait geometry needs square-pixel working media")
    rotation = next((float(item["rotation"]) for item in stream.get("side_data_list", [])
                     if "rotation" in item), 0.0) % 360
    if rotation not in (0, 90, 180, 270):
        raise ValueError("Working footage needs an orthogonal display rotation")
    return (height, width) if rotation in (90, 270) else (width, height)


def canonical_crop(shape, rim):
    width, height = shape
    x, y = rim[0] * width, rim[1] * height
    left, right = max(0, round(x - .14 * tuned.WIDTH)), min(width, round(x + .14 * tuned.WIDTH))
    top, bottom = max(0, round(y - .22 * tuned.HEIGHT)), min(height, round(y + .075 * tuned.HEIGHT))
    return (left, top, right - left, bottom - top), (x - left, y - top)


def portrait_frames(video, shape, crop, start, end):
    width, height = shape
    left, top, crop_w, crop_h = crop
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", str(start),
               "-i", str(video)]
    if end is not None:
        command.extend(["-t", str(end - start)])
    command.extend(["-an", "-sn", "-dn", "-vf",
                    f"fps={tuned.FPS},scale={width}:{height},format=rgb24,crop={crop_w}:{crop_h}:{left}:{top}",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    frame_bytes = crop_w * crop_h * 3
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        assert process.stdout is not None
        try:
            while frame := process.stdout.read(frame_bytes):
                if len(frame) != frame_bytes:
                    raise RuntimeError("Incomplete portrait frame")
                yield frame
        finally:
            process.stdout.close()
            process.wait()
        if process.returncode:
            raise RuntimeError("FFmpeg could not decode the portrait video")


def portrait_observations(video, shape, rim, start=0.0, end=None):
    crop, crop_rim = canonical_crop(shape, rim)
    frames = portrait_frames(video, shape, crop, start, end)
    warmup = list(islice(frames, tuned.BACKGROUND_FRAMES))
    if not warmup:
        return [], crop_rim
    background = bytes(sorted(channel)[len(warmup) // 2] for channel in zip(*warmup))
    previous = background
    observations = []
    for frame in chain(warmup, frames):
        observations.append(list(tuned.moving_components(frame, previous, background, crop[2], crop[3])))
        previous = frame
    return observations, crop_rim


def after_background(recovered):
    return [event for event in recovered if event.samples[0][0] >= tuned.BACKGROUND_FRAMES]


def add_portrait_descents(base, supplements):
    kept = list(base)
    for event in supplements:
        cue = event.cue
        # Keep V2/V3's existing cue-time and evidence-time merge limits.
        if any(abs(cue.evidence - item["evidence_time_seconds"]) <= v3.v2.MERGE_EVIDENCE_SECONDS
               or abs(cue.review - item["time_seconds"]) <= 0.7 for item in kept):
            continue
        kept.append({"time_seconds": cue.review, "evidence_time_seconds": cue.evidence,
                     "proposal_origin": "portrait_sparse_descent", "event_kind": "near_rim_motion",
                     "source": "model", "status": "candidate", "kind": "field_goal", "outcome": "unknown",
                     "points": None, "tag": None})
    return sorted(kept, key=lambda item: (item["time_seconds"], item["evidence_time_seconds"]))


def proposals(video, rim, start=0.0, end=None):
    shape = portrait_shape(*display_dimensions(video))
    original = v3.proposals(video, rim, start, end)
    if shape is None:
        return original
    frames, crop_rim = portrait_observations(video, shape, rim, start, end)
    primary = list(v3.primary_evidence(frames, crop_rim, start))
    recovered = after_background(v3.supplemental_evidence(frames, crop_rim, start))
    # Keep V3's reused-evidence veto in the same portrait coordinate space.
    recovered = [event for event in recovered if not v3.repeated_evidence(event, primary, frames, crop_rim)]
    return add_portrait_descents(original, recovered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="Local video file")
    parser.add_argument("--rim", nargs=2, type=float, required=True, metavar=("X", "Y"),
                        help="Rim center as fractions of the displayed frame, from its top left")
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
    shape = portrait_shape(*display_dimensions(args.video))
    print(json.dumps({
        "input_sha256": checksum,
        "method": "exact V3 plus aspect-preserving portrait sparse descents",
        "timing": "review markers in input playback seconds; release times are not inferred",
        "preroll_seconds": tuned.PRE_ROLL,
        "calibration": {"rim": args.rim, "canonical_display": shape or (tuned.WIDTH, tuned.HEIGHT),
                        "mode": "v3_plus_portrait_descents" if shape else "exact_v3_landscape"},
        "proposals": proposals(args.video, args.rim, args.start, args.end),
    }, indent=2))


if __name__ == "__main__":
    main()
