"""Freeze three cue detectors and compare individual events with the existing matcher."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys

if __package__:
    from . import evaluate_proposals as core
    from . import evaluate_second_pilot as history
else:
    import evaluate_proposals as core
    import evaluate_second_pilot as history

SOURCE_HASHES = {
    "propose_attempts.py": "f719aa107e1c6c16c99abd2d3f273688069c185e313ff9f60c6476e462e81111",
    "propose_attempts_tuned.py": "badbfe9d45790a1ec5ef530aa6e45f0a79678b1c72af2ae2c266ad3495c66e08",
    "propose_attempts_v2.py": "ba689baeaa435015e43921d85c28aa2e05b2bd77aa74fc9e7cd79ccdbc413150",
    "evaluate_proposals.py": history.EVALUATOR,
    "evaluate_second_pilot.py": "7bdc2584f3315a7ee352b53d5717dc9796e27cfd6344bd769ba5c868fce563e5",
}
VERSIONS = {"previous": "propose_attempts_tuned.py", "v2": "propose_attempts_v2.py",
            "candidate": "propose_attempts_v3.py"}
PILOT2 = {
    "report.md": "c0d54693131d1ea47540d74f5d085c2210d665826d6b24c55b7ee0fc57f42c0f",
    "diagnostic-comparison/freeze.json": "1bbe0ecc2d7d1be93221a3ff9e729d9389c274efc7142c3d1b51acad3fb9ae9c",
    "diagnostic-comparison/results.json": "4a1d34036a97f52b3128d1ce53441ebbd8bc24c219eda1ee44143a7c8fbfdbcf",
    "fresh-comparison/freeze.json": "3ec5f12383bae94025e88887ffb4d77768e339548d202fd6392d3de752f61863",
    "fresh-comparison/results.json": "50b0ef15bb016559167ad29ace29f61626a4a7ce3f337efb1ea5823f5bd6846e",
}
DELTAS = {
    "previous_to_v2": ("previous", "v2"),
    "v2_to_candidate": ("v2", "candidate"),
    "previous_to_candidate": ("previous", "candidate"),
}


def event_map(version):
    matches = {m["prediction_index"]: m["label_index"] for m in version["matches"]}
    unscored = set(version["unscored_prediction_indices"])
    repeats = Counter()
    mapped = {}
    for i, cue in enumerate(version["raw_output"]["proposals"]):
        time_key = (core.seconds(cue["time_seconds"]), core.seconds(cue["evidence_time_seconds"]))
        repeats[time_key] += 1
        mapped[(*time_key, repeats[time_key])] = {
            "review_seconds": cue["time_seconds"], "evidence_seconds": cue["evidence_time_seconds"],
            "occurrence": repeats[time_key], "label_index": matches.get(i),
            "status": "unscored" if i in unscored else "tp" if i in matches else "fp",
        }
    return mapped


def event_delta(before, after):
    old, new = event_map(before), event_map(after)
    changes = []
    new_alerts, removed_alerts = [], []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        change = {"change": "added" if a is None else "removed" if b is None else "reassigned",
                  "before": a, "after": b}
        changes.append(change)
        was_false = a is not None and a["status"] == "fp"
        is_false = b is not None and b["status"] == "fp"
        if is_false and not was_false:
            new_alerts.append(change)
        if was_false and not is_false:
            removed_alerts.append(change)
    old_labels = {m["label_index"] for m in before["matches"]}
    new_labels = {m["label_index"] for m in after["matches"]}
    return {"changes": changes, "gained_labels": sorted(new_labels - old_labels),
            "lost_labels": sorted(old_labels - new_labels), "new_false_alerts": new_alerts,
            "removed_false_alerts": removed_alerts}


def qualified(rows):
    pairs = [r["deltas"]["previous_to_candidate"] for r in rows]
    return (any(p["gained_labels"] for p in pairs)
            and not any(p["new_false_alerts"] or p["lost_labels"] for p in pairs)
            and not any(r["deltas"]["v2_to_candidate"]["lost_labels"]
                        or r["deltas"]["v2_to_candidate"]["new_false_alerts"] for r in rows))


def prior_clips():
    clips = history.previous_clips()
    report = core.ROOT / "local-data/detector-pilot-2"
    for name, digest in PILOT2.items():
        core.require(core.sha(report / name) == digest, f"Historical artifact changed: {name}")
    return clips + core.read(report / "fresh-comparison/freeze.json")["clips"]


def freeze(output, phase, files, protocol, decision, candidate_sha):
    pilot = core.ROOT / "local-data/detector-pilot-3"
    output = output.resolve()
    scripts = core.ROOT / "scripts"
    core.require(output.is_relative_to(pilot), "Pilot output must remain in its ignored workspace")
    payload = {**SOURCE_HASHES, VERSIONS["candidate"]: candidate_sha,
               Path(__file__).name: core.sha(Path(__file__))}
    for name, digest in payload.items():
        core.require(core.sha(scripts / name) == digest, f"Unexpected executable hash: {name}")
    earlier = prior_clips()
    clips = [core.materialize_clip(p.resolve(strict=True)) for p in files]
    core.require(clips and len({c["label"]["id"] for c in clips}) == len(clips), "Need unique clip IDs")
    if phase == "fresh":
        core.require(all(Path(c[key]).is_relative_to(pilot / "fresh")
                         for c in clips for key in ("label_file", "video_path")),
                     "Only the new pilot's independently labeled working copies are eligible")
        history.assert_separate_recordings(clips, earlier)
    else:
        available = {(c["label"]["id"], c["label_sha256"], c["label"]["video_sha256"]) for c in earlier}
        core.require(all((c["label"]["id"], c["label_sha256"], c["label"]["video_sha256"]) in available
                         for c in clips), "Development must use the exact historical locked clips")
    manifest = {
        "phase": phase, "frozen_at_utc": core.utc(), "decision": decision, "clips": clips,
        "studio_hostname": subprocess.check_output(["hostname"], text=True).strip(),
        "ffmpeg_version": subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
        "python_version": sys.version, "frozen_source_hashes": payload, "version_files": VERSIONS,
        "protocol_sha256": core.sha(protocol), "previous_pilot2_hashes": PILOT2,
        "excluded_previous_dates": sorted({history.date_of(c["label"]) for c in earlier}),
        "settings": {"same_rim_and_video": True, "start": 0, "end": "full_working_video", "extra_flags": []},
        "matching": {"window_seconds": 1.0, "objective": "max_matches_then_min_absolute_error",
                     "boundary": "half-open score spans, no cross-span matching; every unmatched duplicate is FP"},
        "event_identity": "exact review and evidence timestamp pair, plus one-based occurrence",
    }
    core.require(bool(manifest["studio_hostname"]), "Host identity unavailable")
    output.mkdir(mode=0o700)
    frozen = output / "frozen-source"
    frozen.mkdir(mode=0o700)
    for name, digest in payload.items():
        shutil.copyfile(scripts / name, frozen / name)
        core.require(core.sha(frozen / name) == digest, f"Frozen executable mismatch: {name}")
    shutil.copyfile(protocol, output / "protocol.md")
    core.write_new(output / "freeze.json", manifest)
    print(f"{output / 'freeze.json'} SHA-256 {core.sha(output / 'freeze.json')}")


def evaluate_version(source, clip):
    label = clip["label"]
    command = [sys.executable, str(source), clip["video_path"], "--rim", *map(str, label["rim"])]
    process = subprocess.run(command, check=True, capture_output=True, text=True)
    packet = json.loads(process.stdout)
    core.require(packet["input_sha256"] == label["video_sha256"], "Detector reported a different input hash")
    duration = core.seconds(clip["video_probe"]["duration"])
    cues = packet["proposals"]
    core.require(all(0 <= core.seconds(p["time_seconds"]) <= core.seconds(p["evidence_time_seconds"]) <= duration
                     for p in cues), "Cue times are outside the working clip or out of order")
    return {"command": command, "stderr": process.stderr, "raw_output": packet,
            **core.score_events(label["labels"], cues, label["score_intervals"])}


def run(output):
    output = output.resolve()
    lock = output / "freeze.json"
    manifest = core.read(lock)
    core.require(not (output / "results.json").exists(), "This comparison already has results")
    core.require(core.sha(Path(__file__)) == manifest["frozen_source_hashes"][Path(__file__).name],
                 "Runner changed")
    core.require(core.sha(Path(core.__file__)) == manifest["frozen_source_hashes"][Path(core.__file__).name],
                 "Matcher changed")
    core.require(core.sha(output / "protocol.md") == manifest["protocol_sha256"], "Protocol changed")
    for name, digest in manifest["frozen_source_hashes"].items():
        core.require(core.sha(output / "frozen-source" / name) == digest, f"Frozen source changed: {name}")
    started = core.utc()
    rows = []
    for clip in manifest["clips"]:
        label = clip["label"]
        core.require(core.sha(Path(clip["label_file"])) == clip["label_sha256"], "Locked labels changed")
        core.require(core.sha(Path(clip["video_path"])) == label["video_sha256"], "Locked media changed")
        versions = {}
        for name, script in manifest["version_files"].items():
            versions[name] = evaluate_version(output / "frozen-source" / script, clip)
            m = versions[name]["metrics"]
            print(f"{label['id']} {name}: TP={m['tp']} FP={m['fp']} FN={m['fn']}", flush=True)
        rows.append({"clip": clip, "versions": versions,
                     "deltas": {key: event_delta(versions[a], versions[b]) for key, (a, b) in DELTAS.items()}})

    def totals(group):
        return {name: core.merge_session_metrics([r["versions"][name] for r in group]) for name in VERSIONS}

    sessions = sorted({row["clip"]["label"]["session"] for row in rows})
    result = {
        "frozen_phase": manifest["phase"], "freeze_sha256": core.sha(lock), "started_at_utc": started,
        "completed_at_utc": core.utc(), "clips": rows, "pooled": totals(rows),
        "sessions": {s: totals([r for r in rows if r["clip"]["label"]["session"] == s]) for s in sessions},
        "clean_improvement": qualified(rows),
    }
    core.write_new(output / "results.json", result)
    print(json.dumps(result["pooled"], indent=2))
    print(f"Clean improvement = {result['clean_improvement']}. Results SHA-256 {core.sha(output / 'results.json')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("freeze")
    setup.add_argument("output", type=Path)
    setup.add_argument("--phase", choices=("development", "fresh"), required=True)
    setup.add_argument("--labels", type=Path, nargs="+", required=True)
    setup.add_argument("--protocol", type=Path, required=True)
    setup.add_argument("--decision", required=True)
    setup.add_argument("--candidate-sha", required=True)
    execute = commands.add_parser("run")
    execute.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args.output, args.phase, args.labels, args.protocol, args.decision, args.candidate_sha)
    else:
        run(args.output)


if __name__ == "__main__":
    main()
