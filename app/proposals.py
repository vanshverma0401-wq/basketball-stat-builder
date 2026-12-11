"""Import explicit model suggestions for the exact video previously analyzed."""

from pathlib import Path
import argparse
import hashlib
import json
import os

from .server import PROJECT, Shot
from .store import Store


def import_proposals(data_root, video_id, packet):
    store = Store(data_root)
    with store.media_path(video_id).open("rb") as f:
        media_sha = hashlib.file_digest(f, "sha256").hexdigest()
    if packet.get("input_sha256") != media_sha:
        raise ValueError("Proposal input does not match the library video's exact video bytes")
    proposals = []
    for item in packet["proposals"]:
        if (item.get("status"), item.get("source")) != ("candidate", "model"):
            raise ValueError("Model imports must be marked as candidates")
        values = Shot(
            time_seconds=item["time_seconds"], status="candidate", outcome=item.get("outcome", "unknown"),
            points=item.get("points"), tag=item.get("tag"),
        ).model_dump()
        key = "model:" + hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        proposals.append((key, values))
    return store.add_proposals(video_id, proposals)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video_id")
    parser.add_argument("packet", type=Path)
    parser.add_argument("--data-dir", type=Path,
                        default=Path(os.environ.get("BASKETBALL_DATA_DIR", PROJECT / "local-data")))
    options = parser.parse_args()
    view = import_proposals(options.data_dir, options.video_id, json.loads(options.packet.read_text()))
    print(json.dumps({"video": view["video"], "candidates": sum(
        shot["source"] == "model" and shot["status"] == "candidate" for shot in view["shots"]
    ), "stats": view["stats"]}, indent=2))


if __name__ == "__main__":
    main()
