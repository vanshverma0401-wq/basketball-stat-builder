"""Install clearly labeled local review fixtures without overwriting edits."""

from pathlib import Path
import argparse
import hashlib
import json
import subprocess

from .server import PROJECT, Shot, probe_duration
from .store import install_fixture

DATA = PROJECT / "local-data"
SYNTHETIC_SHOTS = [
    Shot(time_seconds=1, outcome="made", points=2, tag="layup"),
    Shot(time_seconds=2, outcome="missed", points=3, tag="jump"),
    Shot(time_seconds=3),
    Shot(time_seconds=4, kind="free_throw", outcome="made"),
    Shot(time_seconds=5, outcome="made", points=3, status="candidate"),
    Shot(time_seconds=6, outcome="missed", points=2, status="dismissed"),
]


def install_synthetic(data_root):
    samples = data_root / "samples"
    samples.mkdir(parents=True, exist_ok=True, mode=0o700)
    media = samples / "synthetic-review.mp4"
    if not media.exists():
        tmp = media.with_suffix(".partial.mp4")
        court = (
            "drawbox=x=35:y=35:w=890:h=470:color=0xb98e54@0.5:t=2,"
            "drawbox=x=480:y=35:w=2:h=470:color=0xb98e54@0.55:t=fill,"
            "drawbox=x=35:y=170:w=185:h=200:color=0xb98e54@0.6:t=2,"
            "drawbox=x=740:y=170:w=185:h=200:color=0xb98e54@0.6:t=2"
        )
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-n",
             "-f", "lavfi", "-i", "color=c=0x292219:s=960x540:r=24:d=12",
             "-f", "lavfi", "-i", "color=c=0xfaac55:s=14x14:r=24:d=12",
             "-filter_complex", f"[0:v]{court}[court];[court][1:v]overlay=x='62+70*t':y='263-68*sin(t)'",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)],
            check=True,
        )
        tmp.replace(media)
    return install_fixture(data_root, "synthetic-review", "Synthetic review fixture",
                           probe_duration(media), media, [shot.model_dump() for shot in SYNTHETIC_SHOTS])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--media", type=Path, help="Browser compatible local MP4 excerpt")
    parser.add_argument("--events", type=Path, help="JSON list of manually marked shot objects")
    parser.add_argument("--id", default="manual-review")
    parser.add_argument("--title", default="Local clip · manual fixture")
    options = parser.parse_args()
    if bool(options.media) != bool(options.events):
        parser.error("--media and --events must accompany each other")
    if options.media:
        if not options.id or not all(c.isascii() and (c.isalnum() or c in "-_") for c in options.id):
            parser.error("--id must contain only ASCII letters, digits, hyphens, or underscores")
        document = json.loads(options.events.read_text())
        if isinstance(document, dict):
            with options.media.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if document.get("working_copy_sha256") != digest:
                parser.error("The marked sidecar does not match the working copy")
            document = document["events"]
        events = [Shot.model_validate({k: v for k, v in shot.items() if k in Shot.model_fields}).model_dump()
                  for shot in document]
        board = install_fixture(options.data_dir, options.id, options.title, probe_duration(options.media),
                                options.media, events)
    else:
        board = install_synthetic(options.data_dir)
    print(json.dumps({"video": board["video"], "stats": board["stats"]}, indent=2))


if __name__ == "__main__":
    main()
