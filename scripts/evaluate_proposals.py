"""Freeze and score clip-local shot proposals without touching the review database."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

TOLERANCE = Decimal("1.0")
BASELINE_SHA256 = "f719aa107e1c6c16c99abd2d3f273688069c185e313ff9f60c6476e462e81111"
SCRIPT_NAMES = {"baseline": "propose_attempts.py", "tuned": "propose_attempts_tuned.py"}
ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def seconds(value):
    number = Decimal(str(value))
    require(number.is_finite(), f"Nonfinite time: {value}")
    return number


def match_times(labels, predictions, tolerance=TOLERANCE):
    """Get one-to-one pairs: maximize count, then minimize total absolute error."""
    truth = sorted(enumerate(map(seconds, labels)), key=lambda event: (event[1], event[0]))
    alerts = sorted(enumerate(map(seconds, predictions)), key=lambda event: (event[1], event[0]))
    limit = seconds(tolerance)
    require(limit >= 0, "Tolerance cannot be negative")
    # For sorted 1D times, uncrossing two pairs preserves the tolerance
    # constraint and cannot increase their total absolute error.
    @lru_cache(None)
    def solve(i, j):
        if i == len(truth) or j == len(alerts):
            return 0, Decimal(0), ()
        options = [solve(i + 1, j), solve(i, j + 1)]
        gap = abs(truth[i][1] - alerts[j][1])
        if gap <= limit:
            count, error, pairs = solve(i + 1, j + 1)
            options.append((count - 1, error + gap, ((i, j), *pairs)))
        return min(options)

    return [(truth[i][0], alerts[j][0]) for i, j in solve(0, 0)[2]]


def metrics(tp, fp, fn, duration, signed_errors):
    absolute = [abs(error) for error in signed_errors]
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "false_alerts_per_minute": 60 * fp / float(duration),
        "scored_seconds": float(duration),
        "mean_absolute_error_seconds": float(sum(absolute) / len(absolute)) if absolute else None,
        "mean_signed_error_seconds": float(sum(signed_errors) / len(signed_errors)) if signed_errors else None,
        "max_absolute_error_seconds": float(max(absolute)) if absolute else None,
    }


def score_events(labels, predictions, score_intervals):
    segments = [(seconds(a), seconds(b)) for a, b in score_intervals]
    require(segments and all(0 <= a < b for a, b in segments), "Invalid score intervals")
    require(all(b <= c for (_, b), (c, _) in zip(segments, segments[1:])), "Overlapping or unsorted intervals")
    reference = [seconds(event["time_seconds"]) for event in labels]
    cues = [seconds(event["time_seconds"]) for event in predictions]
    matches = []
    scored_labels, scored_predictions = set(), set()
    for a, b in segments:
        label_ids = [i for i, t in enumerate(reference) if a <= t < b]
        cue_ids = [i for i, t in enumerate(cues) if a <= t < b]
        scored_labels.update(label_ids)
        scored_predictions.update(cue_ids)
        matches.extend((label_ids[i], cue_ids[j]) for i, j in match_times(
            [reference[i] for i in label_ids], [cues[j] for j in cue_ids],
        ))
    paired_labels = {i for i, _ in matches}
    paired_predictions = {j for _, j in matches}
    errors = [cues[j] - reference[i] for i, j in matches]
    return {
        "metrics": metrics(len(matches), len(scored_predictions - paired_predictions),
                           len(scored_labels - paired_labels), sum(b - a for a, b in segments), errors),
        "matches": [{"label_index": i, "prediction_index": j,
                     "label_seconds": float(reference[i]), "prediction_seconds": float(cues[j]),
                     "signed_error_seconds": float(e), "absolute_error_seconds": float(abs(e))}
                    for (i, j), e in zip(matches, errors, strict=True)],
        "false_positive_indices": sorted(scored_predictions - paired_predictions),
        "false_negative_indices": sorted(scored_labels - paired_labels),
        "unscored_label_indices": sorted(set(range(len(labels))) - scored_labels),
        "unscored_prediction_indices": sorted(set(range(len(predictions))) - scored_predictions),
    }


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text())


def write_new(path, value):
    with path.open("x") as f:
        json.dump(value, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")


def video_probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,avg_frame_rate:format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    data = json.loads(result.stdout)
    return {"duration": float(data["format"]["duration"]), **data["streams"][0]}


def materialize_clip(label_file):
    data = read(label_file)
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", data["id"]), "Invalid clip ID")
    require(bool(data["session"]), "Missing session identity")
    require(0 <= seconds(data["source_start_seconds"]) < seconds(data["source_end_seconds"]),
            "Invalid source interval")
    video = (label_file.parent / data["video_file"]).resolve(strict=True)
    require(video.is_relative_to(ROOT / "local-data"), "Only ignored local working media is allowed")
    require(sha(video) == data["video_sha256"], f"Video digest changed: {video.name}")
    probe = video_probe(video)
    require(len(data["rim"]) == 2 and all(0 < seconds(p) < 1 for p in data["rim"]), "Invalid normalized rim")
    require(all(0 <= seconds(event["time_seconds"]) <= seconds(probe["duration"]) for event in data["labels"]),
            "Human label outside video")
    require(all(seconds(end) <= seconds(probe["duration"]) for _, end in data["score_intervals"]),
            "Score interval extends beyond the working video")
    score_events(data["labels"], [], data["score_intervals"])
    return {"label": data, "label_file": str(label_file), "label_sha256": sha(label_file),
            "video_path": str(video), "video_probe": probe}


def freeze(output, phase, files, decision, excluded_sessions, protocol):
    output = output.resolve()
    require(output.is_relative_to(ROOT / "local-data"), "Pilot output must stay in ignored local data")
    sources = {name: ROOT / "scripts" / file for name, file in SCRIPT_NAMES.items()}
    require(sha(sources["baseline"]) == BASELINE_SHA256, "Original baseline changed")
    clips = [materialize_clip(path.resolve(strict=True)) for path in files]
    ids = [row["label"]["id"] for row in clips]
    sessions = [row["label"]["session"] for row in clips]
    require(clips and len(set(ids)) == len(ids), "Freeze needs unique clip IDs")
    require(phase != "heldout" or not set(sessions).intersection(excluded_sessions),
            "Held-out sessions overlap development")
    manifest = {
        "phase": phase, "frozen_at_utc": utc(), "studio_hostname": subprocess.check_output(["hostname"], text=True).strip(),
        "ffmpeg_version": subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
        "python_version": sys.version, "decision": decision, "clips": clips,
        "excluded_development_sessions": sorted(set(excluded_sessions)),
        "evaluator_sha256": sha(Path(__file__)),
        "protocol_sha256": sha(protocol) if protocol else None,
        "sources": {name: {"file": path.name, "sha256": sha(path)} for name, path in sources.items()},
        "matching": {"window_seconds": float(TOLERANCE), "objective": "max_matches_then_min_absolute_error",
                     "boundary": "half-open score intervals; pair only in the same interval; all unmatched alerts count"},
        "settings": {"detector_start_seconds": 0, "detector_end": "end_of_working_video",
                     "detector_flags": "both receive same locked rim center; no other per-clip flags"},
    }
    output.mkdir(mode=0o700)
    directory = output / "frozen-source"
    directory.mkdir(mode=0o700)
    for path in (*sources.values(), Path(__file__)):
        shutil.copyfile(path, directory / path.name)
    if protocol:
        shutil.copyfile(protocol, output / "protocol.md")
    write_new(output / "freeze.json", manifest)
    print(f"{output / 'freeze.json'}  SHA-256 {sha(output / 'freeze.json')}")


def merge_session_metrics(rows):
    counts = [r["metrics"] for r in rows]
    errors = [seconds(pair["signed_error_seconds"]) for r in rows for pair in r["matches"]]
    return metrics(*(sum(c[key] for c in counts) for key in ("tp", "fp", "fn")),
                   sum(c["scored_seconds"] for c in counts), errors)


def run(output):
    output = output.resolve()
    lock = output / "freeze.json"
    manifest = read(lock)
    require(not (output / "results.json").exists(), "This frozen comparison already has results")
    require(sha(Path(__file__)) == manifest["evaluator_sha256"], "Evaluator changed since freeze")
    if manifest["protocol_sha256"] is not None:
        require(sha(output / "protocol.md") == manifest["protocol_sha256"], "Scoring protocol changed since freeze")
    for key, src in manifest["sources"].items():
        require(sha(output / "frozen-source" / src["file"]) == src["sha256"], f"Frozen {key} source changed")
    started = utc()
    rows = []
    for clip in manifest["clips"]:
        label = clip["label"]
        video = Path(clip["video_path"])
        require(sha(Path(clip["label_file"])) == clip["label_sha256"], "Original locked labels changed")
        require(sha(video) == label["video_sha256"], "Locked media changed")
        # Feed each executable the same working file and the same full decode span.
        options = [str(video), "--rim", *map(str, label["rim"])]
        outputs = {}
        for key, src in manifest["sources"].items():
            command = [sys.executable, str(output / "frozen-source" / src["file"]), *options]
            process = subprocess.run(command, check=True, capture_output=True, text=True)
            packet = json.loads(process.stdout)
            require(packet["input_sha256"] == label["video_sha256"], "Detector reported different video digest")
            predictions = packet["proposals"]
            require(all(0 <= seconds(p["time_seconds"]) <= seconds(clip["video_probe"]["duration"])
                        for p in predictions), "Detector emitted a cue outside the working video")
            outputs[key] = {
                "command": command, "stderr": process.stderr, "raw_output": packet,
                **score_events(label["labels"], predictions, label["score_intervals"]),
            }
            m = outputs[key]["metrics"]
            print(f"{label['id']:20s} {key:8s} TP={m['tp']} FP={m['fp']} FN={m['fn']}", flush=True)
        rows.append({"clip": clip, "versions": outputs})
    result = {
        "started_at_utc": started, "completed_at_utc": utc(),
        "frozen_phase": manifest["phase"], "freeze_sha256": sha(lock), "clips": rows,
        "pooled": {name: merge_session_metrics([row["versions"][name] for row in rows]) for name in SCRIPT_NAMES},
        "sessions": {session: {name: merge_session_metrics([row["versions"][name] for row in rows
                                                          if row["clip"]["label"]["session"] == session])
                               for name in SCRIPT_NAMES}
                     for session in sorted({row["clip"]["label"]["session"] for row in rows})},
    }
    write_new(output / "results.json", result)
    print(json.dumps(result["pooled"], indent=2))
    print(f"Results SHA-256 {sha(output / 'results.json')}")


def main():
    command = argparse.ArgumentParser(description=__doc__)
    operations = command.add_subparsers(dest="operation", required=True)
    setup = operations.add_parser("freeze")
    setup.add_argument("output", type=Path)
    setup.add_argument("--phase", choices=("development", "heldout"), required=True)
    setup.add_argument("--decision", required=True)
    setup.add_argument("--protocol", type=Path)
    setup.add_argument("--exclude-development-session", action="append", default=[])
    setup.add_argument("--labels", type=Path, nargs="+", required=True)
    execute = operations.add_parser("run")
    execute.add_argument("output", type=Path)
    options = command.parse_args()
    if options.operation == "freeze":
        freeze(options.output, options.phase, options.labels, options.decision,
               options.exclude_development_session, options.protocol)
    else:
        run(options.output)


if __name__ == "__main__":
    main()
