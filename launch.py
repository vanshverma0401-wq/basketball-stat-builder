"""Verify and launch the public Stat Builder V1 prototype."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import uvicorn

PREVIEW = Path(__file__).resolve().parent
VERSION = "v1.0.0-prototype.1"
RUN = PREVIEW / "detector"
CANDIDATE = RUN / "coverage-recovery/comparison-v2/frozen-source/run_candidate.py"
CANDIDATE_SHA = "5f4ec7ada3cfa4129c55c9aad245ef2799b6a800317c253c5267534f6397f0af"
FROZEN = (
    ("coverage-recovery/comparison-v2", "b6ac26750fb988d73d085908387488a1503dda37fab8d1bf0f669d2a09aca5c9"),
    ("unified-release/comparison", "4392a09f08b19fe6b4919d0321af12ddc99930153796711e064af1583f6c7176"),
    ("attempt2/comparison", "a5988a25c4865b01809afc57e042e05d0ec0b5fe4efcb0384d972336c6a5fead"),
)


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_release():
    manifest = json.loads((PREVIEW / "manifest.json").read_text())
    if manifest["version"] != VERSION:
        raise ValueError("Unexpected Stat Builder release version.")
    for name, expected in manifest["files"].items():
        path = (PREVIEW / name).resolve()
        if not path.is_relative_to(PREVIEW) or sha(path) != expected:
            raise ValueError(f"V1 source has changed: {name}")
    if sha(CANDIDATE) != CANDIDATE_SHA:
        raise ValueError("The detector changed from the qualified receipt.")
    for location, expected in FROZEN:
        compilation = RUN / location
        lock = compilation / "freeze.json"
        if sha(lock) != expected:
            raise ValueError(f"The {location} baseline manifest changed.")
        source = compilation / "frozen-source"
        for name, locked in json.loads(lock.read_text())["source_hashes"].items():
            file = (source / name).resolve()
            if not file.is_relative_to(source.resolve()) or sha(file) != locked:
                raise ValueError(f"Frozen baseline source changed: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8910)
    parser.add_argument("--data", type=Path, default=PREVIEW / "local-data-v1")
    parser.add_argument("--verify", action="store_true", help="Check the immutable release files and exit.")
    args = parser.parse_args()
    data = args.data.resolve()
    if not data.is_relative_to(PREVIEW) or data == PREVIEW:
        parser.error("Use a private subdirectory of this preview for its data.")
    try:
        verify_release()
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))
    if args.verify:
        print(f"{VERSION} verified | manifest SHA-256 {sha(PREVIEW / 'manifest.json')}")
        return

    from app import server

    def detector(media, rim):
        command = [sys.executable, "-B", str(CANDIDATE), str(media), "--camera", "fixed",
                   "--rim", *map(str, rim)]
        try:
            completed = subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
            return json.loads(completed.stdout)
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            raise server.SuggestionError("Suggestions need a supported fixed-camera portrait clip. "
                                         "You can continue manual review.") from exc

    server.run_v3 = detector
    uvicorn.run(server.create_app(data), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
