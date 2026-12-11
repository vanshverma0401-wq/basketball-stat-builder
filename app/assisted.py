"""Run the frozen local V3 detector and save unreviewed cues."""

from pathlib import Path
import hashlib
import json
import math
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]


class SuggestionError(RuntimeError):
    pass


def run_v3(media, rim):
    command = [sys.executable, str(PROJECT / "scripts/propose_attempts_v3.py"),
               str(media), "--rim", *map(str, rim)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=180, check=True)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        raise SuggestionError("V3 took too long. Continue manual review or retry with a shorter clip.") from exc
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        raise SuggestionError("V3 could not read this clip. Continue manual review or retry suggestions.") from exc


def import_v3(store, video_id, media, packet):
    try:
        with media.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if packet["input_sha256"] != digest:
            raise ValueError("Wrong input video")
        values = []
        for cue in packet["proposals"]:
            review, evidence = cue["time_seconds"], cue["evidence_time_seconds"]
            if (not math.isfinite(review) or not math.isfinite(evidence)
                or not 0 <= review <= evidence
                or cue["status"] != "candidate" or cue["source"] != "model"):
                raise ValueError("Invalid suggestion")
            values.append((round(review, 3), round(evidence, 3)))
        return store.add_v3_cues(video_id, values)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SuggestionError("The suggestion result could not be saved. Continue manual review or retry.") from exc
