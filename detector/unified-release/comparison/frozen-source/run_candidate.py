"""Dispatch the verified follow-through branches without changing either algorithm."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import propose_attempts_fixed_ascent as fixed
import propose_attempts_tracked_rim as moving


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--camera", choices=("fixed", "moving"), required=True)
    parser.add_argument("--rim", nargs=2, type=float, required=True)
    parser.add_argument("--rim-track", type=Path)
    args = parser.parse_args()
    if not args.video.is_file() or not all(math.isfinite(v) and 0 < v < 1 for v in args.rim):
        parser.error("Expected a local video and normalized coordinates.")
    with args.video.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if args.camera == "fixed":
        if args.rim_track is not None or fixed.frozen.eligible_shape(args.video, "fixed") is None:
            parser.error("The fixed branch needs a supported square-pixel portrait without a rim track.")
        cues = fixed.proposals(args.video, args.rim, camera="fixed")
    else:
        if args.rim_track is None:
            parser.error("The moving control must have a frozen, independent hoop track.")
        measured = json.loads(args.rim_track.read_text())
        if measured["input_sha256"] != digest:
            parser.error("The track belongs to a different clip.")
        cues = moving.proposals(args.video, args.rim, camera="moving", track=moving.RimTrack.from_payload(measured))
    print(json.dumps({"input_sha256": digest, "camera": args.camera, "proposals": cues}, indent=2))


if __name__ == "__main__":
    main()
