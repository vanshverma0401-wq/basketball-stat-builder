# Basketball Stat Builder

Basketball Stat Builder examines how timestamped shot suggestions can support auditable review of basketball practice video. It combines deterministic rim-based cues with an editable shot log: historical acceptance on a private practice clip ended with **9 attempts, 6 makes, and 3 misses**, while the public synthetic workflow check ended with **2 attempts, 1 make, and 1 miss**. The [technical report](docs/technical-report.md) explains the method, the separate acceptance checks, and the limits of these examples.

**Status:** public prototype `v1.0.0-prototype.1`, December 2026. It runs locally on your own clips; what comes next is in the [roadmap](ROADMAP.md).

![The review page after the synthetic demo: the clip, the shot timeline and a box score showing 2 attempts, 1 made, 1 missed](docs/assets/review-box-score.png)

*The review page after the bundled seven-second synthetic clip has been reviewed: one suggested shot confirmed as made, one shot added by hand as missed, and the box score that results. The clip is drawn shapes, not real footage.*

<details>
<summary>The shot review queue, with release and rim frames for a suggested shot</summary>

![The shot review queue showing frames around the release and at the rim, with Made, Missed, Inspect and Reject buttons](docs/assets/review-queue.png)

</details>

## Run locally

Prerequisites are Python 3.11 or later, uv, and FFmpeg with FFprobe and H.264 encoding support on your PATH. The release was tested with Python 3.13. Open the page in a browser with H.264 playback support.

```sh
uv sync --locked --python 3.13
uv run --locked python -B launch.py --verify
uv run --locked python -B launch.py --data ./local-data-demo
```

Open [localhost:8910](http://127.0.0.1:8910/) and upload `tests/fixtures/synthetic-portrait-review.mp4` for a seven-second demo made from drawn shapes. The app binds to loopback and keeps the uploaded video and SQLite review state in `local-data-demo/`. Give a new checkout-local path to `--data` for a separate review. Stop the server with Control-C.

1. Play the clip and use the timestamp and frame controls to find a release. To try suggestions, calibrate the rim on the fixed portrait and run the scan.
2. Check the release and what happens at the rim. Correct a suggested time and confirm Made or Missed. Use **Add shot** for an observed attempt that has no cue. Set scoring type, points, and tag as appropriate.
3. Check the box score and shot log. **Export shots CSV** downloads confirmed rows for the selected clip in timestamp order. Unresolved confirmed outcomes remain explicit, and pending suggestions and dismissed shots stay out of the export.

## Verify the release

```sh
shasum -a 256 -c SHA256SUMS.txt
BASKETBALL_DATA_DIR="$PWD/local-data-test" uv run --locked python -B -m pytest -q -p no:cacheprovider
```

The public version `v1.0.0-prototype.1` comes from the frozen local V1 package and retains its deterministic suggestion logic. The public adaptations add CSV export and its regression test, replace local fixture defaults and paths with generic ones, and retain just source digests from the detector receipts. `manifest.json` pins runtime and V1 test source. `SHA256SUMS.txt` covers the complete release tree except the checksum file itself. [Verification and browser reproduction](docs/verification.md)

The historical check on a private practice clip recorded nine reviewed attempts, six makes, and three misses. That check and the frozen 69-test result are separate from this release’s 70-test public suite and its synthetic browser qualification. The two-reviewer study is designed and planned next; human timing and accuracy results are unavailable. The learned tracker is an experimental extension outside this release. [Project sheet](docs/project-sheet.md) · [Technical report](docs/technical-report.md)

This prototype was developed collaboratively with AI assistance. Vansh defined the workflow and supplied his own practice footage for private evaluation. Codex/ChatGPT assisted with implementation, testing, frame review, and documentation. [Contributions](CONTRIBUTIONS.md)

Original code is licensed under the [MIT License](LICENSE). Third-party dependencies retain their own terms. Use your own footage or footage you have permission to use; private practice footage and externally authored evaluation footage are outside this source package.
