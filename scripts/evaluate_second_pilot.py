"""Use the existing shot evaluator with the first tuned detector as comparator."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

if __package__:
    from . import evaluate_proposals as core
else:
    import evaluate_proposals as core

CURRENT_TUNED = "badbfe9d45790a1ec5ef530aa6e45f0a79678b1c72af2ae2c266ad3495c66e08"
EVALUATOR = "825e66f5c50202e4f7fa6ab1e41b2a6b14d4c80d3f99a30ddc4d461e1b2153d7"
HISTORY = {
    "development-comparison": ("37c62c9c6832e5d2fc386e9cb7e4c9f737eb54c1160b39c34740a310946742ce",
                               "cf0402bea75dcebe21659997aec6f33548dbb45057eae4a64e691a3b6b4032c7"),
    "heldout-comparison": ("747f3bcff916bb660a2cb3a9cf0d136e7b4c5e6a9e2d6f21671a31212cfd91c5",
                           "c51927d023d252aa4302035b98f980459bb1d1fb11806456b21e4dc1f061ee1b"),
}


def date_of(label):
    if label.get("recording_date"):
        day = label["recording_date"]
    elif label["session"] == "legacy-img8960-layup-session":
        day = "2026-09-19"
    else:
        match = re.match(r"\d{4}-\d{2}-\d{2}", label["session"])
        day = match.group() if match else None
    core.require(day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day), f"Missing recording date: {label['session']}")
    return day


def assert_separate_recordings(fresh, history):
    checks = {
        "session": lambda label: label["session"],
        "recording date": date_of,
        "source": lambda label: Path(label["source_path"]).name.casefold(),
        "media hash": lambda label: label["video_sha256"],
    }
    for name, get in checks.items():
        seen = {get(row["label"]) for row in history}
        for row in fresh:
            value = get(row["label"])
            core.require(value not in seen, f"Fresh {name} overlaps prior or another fresh clip: {value}")
            seen.add(value)


def resolve_versions(scripts, candidate_sha):
    original = scripts / "propose_attempts.py"
    comparator = scripts / "propose_attempts_tuned.py"
    core.require(core.sha(original) == core.BASELINE_SHA256, "Original detector changed")
    core.require(core.sha(comparator) == CURRENT_TUNED, "Previous tuned detector changed")
    variants = {"baseline": {"file": comparator.name, "sha256": CURRENT_TUNED}}
    dependencies = {original.name: core.BASELINE_SHA256}
    if candidate_sha:
        candidate = scripts / "propose_attempts_v2.py"
        core.require(core.sha(candidate) == candidate_sha, "Candidate hash differs from the chosen version")
        variants["tuned"] = {"file": candidate.name, "sha256": candidate_sha}
    return variants, dependencies


def previous_clips():
    clips = []
    previous_root = core.ROOT / "local-data/detector-pilot"
    for name, (freeze_sha, results_sha) in HISTORY.items():
        location = previous_root / name
        core.require(core.sha(location / "freeze.json") == freeze_sha, f"Previous {name} freeze changed")
        core.require(core.sha(location / "results.json") == results_sha, f"Previous {name} results changed")
        clips.extend(core.read(location / "freeze.json")["clips"])
    return clips


def freeze(output, phase, label_files, protocol, decision, candidate_sha):
    pilot = core.ROOT / "local-data/detector-pilot-2"
    output = output.resolve()
    core.require(output.is_relative_to(pilot), "Second pilot output must stay in its ignored workspace")
    script_root = core.ROOT / "scripts"
    variants, dependencies = resolve_versions(script_root, candidate_sha)
    core.require(core.sha(Path(core.__file__)) == EVALUATOR, "Existing evaluator changed")
    prior = previous_clips()
    clips = [core.materialize_clip(path.resolve(strict=True)) for path in label_files]
    core.require(clips and len({r["label"]["id"] for r in clips}) == len(clips), "Need unique clip IDs")
    if phase == "fresh":
        core.require(all(Path(c["label_file"]).is_relative_to(pilot / "fresh") for c in clips),
                     "Fresh clips must come from the new pilot's blinded label folder")
        core.require(all(Path(c["video_path"]).is_relative_to(pilot / "fresh") for c in clips),
                     "Fresh media must come from the new pilot's working copies")
        assert_separate_recordings(clips, prior)
    else:
        heldout = core.read(core.ROOT / "local-data/detector-pilot/heldout-comparison/freeze.json")["clips"]
        core.require({(c["label"]["id"], c["label_sha256"]) for c in clips} ==
                     {(c["label"]["id"], c["label_sha256"]) for c in heldout},
                     "Development comparison must use the exact two prior held-out clips")
    copied = {
        **dependencies, **{v["file"]: v["sha256"] for v in variants.values()},
        Path(core.__file__).name: EVALUATOR, Path(__file__).name: core.sha(Path(__file__)),
    }
    manifest = {
        "phase": phase, "frozen_at_utc": core.utc(), "decision": decision,
        "studio_hostname": subprocess.check_output(["hostname"], text=True).strip(),
        "ffmpeg_version": subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
        "python_version": sys.version,
        "sources": variants, "dependencies": dependencies, "frozen_source_hashes": copied,
        "evaluator_sha256": EVALUATOR, "protocol_sha256": core.sha(protocol), "clips": clips,
        "previous_freeze_and_result_hashes": HISTORY,
        "excluded_previous_dates": sorted({date_of(c["label"]) for c in prior}),
        "matching": {"window_seconds": 1.0, "objective": "max_matches_then_min_absolute_error",
                     "boundary": "half-open scoring spans; match within the same span; duplicates count as extra alerts"},
        "settings": {"detector_start_seconds": 0, "detector_end": "end_of_working_video",
                     "same_rim_and_clip": True, "extra_per_clip_flags": []},
    }
    core.require(bool(manifest["studio_hostname"]), "Host identity unavailable")
    output.mkdir(mode=0o700)
    directory = output / "frozen-source"
    directory.mkdir(mode=0o700)
    for name, digest in copied.items():
        shutil.copyfile(script_root / name, directory / name)
        core.require(core.sha(directory / name) == digest, f"Snapshot source changed: {name}")
    shutil.copyfile(protocol, output / "protocol.md")
    core.write_new(output / "freeze.json", manifest)
    print(f"{output / 'freeze.json'}  SHA-256 {core.sha(output / 'freeze.json')}")


def run_comparator_only(output, manifest):
    started = core.utc()
    rows = []
    source = output / "frozen-source" / manifest["sources"]["baseline"]["file"]
    for clip in manifest["clips"]:
        label = clip["label"]
        video = Path(clip["video_path"])
        core.require(core.sha(Path(clip["label_file"])) == clip["label_sha256"], "Locked labels changed")
        core.require(core.sha(video) == label["video_sha256"], "Locked media changed")
        command = [sys.executable, str(source), str(video), "--rim", *map(str, label["rim"])]
        process = subprocess.run(command, check=True, capture_output=True, text=True)
        packet = json.loads(process.stdout)
        core.require(packet["input_sha256"] == label["video_sha256"], "Detector reported a different video")
        predictions = packet["proposals"]
        core.require(all(0 <= core.seconds(p["time_seconds"]) <= core.seconds(clip["video_probe"]["duration"])
                         for p in predictions), "Detector emitted a cue outside the working video")
        score = core.score_events(label["labels"], predictions, label["score_intervals"])
        rows.append({"clip": clip, "versions": {"baseline": {"command": command, "stderr": process.stderr,
                                                              "raw_output": packet, **score}}})
        print(label["id"], score["metrics"], flush=True)
    def totals(selected):
        return {"baseline": core.merge_session_metrics([row["versions"]["baseline"] for row in selected])}
    sessions = sorted({row["clip"]["label"]["session"] for row in rows})
    result = {"started_at_utc": started, "completed_at_utc": core.utc(), "frozen_phase": manifest["phase"],
              "freeze_sha256": core.sha(output / "freeze.json"), "clips": rows, "pooled": totals(rows),
              "sessions": {s: totals([r for r in rows if r["clip"]["label"]["session"] == s]) for s in sessions}}
    core.write_new(output / "results.json", result)
    print(json.dumps(result["pooled"], indent=2))


def run(output):
    output = output.resolve()
    manifest = core.read(output / "freeze.json")
    core.require(not (output / "results.json").exists(), "This frozen comparison already has results")
    core.require(core.sha(Path(__file__)) == manifest["frozen_source_hashes"][Path(__file__).name],
                 "Second-pilot wrapper changed since freeze")
    for name, digest in manifest["frozen_source_hashes"].items():
        core.require(core.sha(output / "frozen-source" / name) == digest, f"Frozen source changed: {name}")
    core.require(core.sha(output / "protocol.md") == manifest["protocol_sha256"], "Protocol changed since freeze")
    if "tuned" in manifest["sources"]:
        core.run(output)
    else:
        run_comparator_only(output, manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("freeze")
    setup.add_argument("output", type=Path)
    setup.add_argument("--phase", choices=("diagnostic", "fresh"), required=True)
    setup.add_argument("--labels", type=Path, nargs="+", required=True)
    setup.add_argument("--protocol", type=Path, required=True)
    setup.add_argument("--decision", required=True)
    variant = setup.add_mutually_exclusive_group(required=True)
    variant.add_argument("--candidate-sha")
    variant.add_argument("--comparator-only", action="store_true")
    execute = commands.add_parser("run")
    execute.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args.output, args.phase, args.labels, args.protocol, args.decision, args.candidate_sha)
    else:
        run(args.output)


if __name__ == "__main__":
    main()
