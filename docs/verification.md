# V1 prototype verification

## Fresh source qualification

The public prototype was tested from a separate checkout and a fresh virtual environment with Python 3.13.17 on arm64 macOS. The launcher verified the runtime manifest. The full V1 suite passed **70 tests**, including the new CSV endpoint test. The suite reported one Starlette TestClient dependency deprecation warning. The JavaScript syntax check also passed.

## Fresh synthetic browser acceptance

Chrome 158.0.8127.108 opened an empty SQLite store and uploaded the bundled seven-second, 288 × 512 H.264 portrait via the normal file picker. The clip consists of generated shapes, with a drawn release at 2.000 s and a second drawn release at 5.000 s. The fixture generator is included. This is a workflow check on one synthetic clip.

| Check | Observed result |
| --- | --- |
| Normal playback and navigation | Played continuously from 0 to 7.000 s at 1×. Timeline selection sought to 5.003 s. |
| Suggested shot and correction | Real scan proposed one cue at 2.177 s. The release picker selected the 2.000 s native frame. The guarded update retained the cue ID and saved a made 2PT. |
| Manual addition | The normal editor created a separate missed 3PT at 5.000 s. |
| Statistics and persistence | 2 attempts, 1 make, 1 miss, 0 pending, 50.0% FG, 1/1 2PT, and 0/1 3PT. Reload preserved both rows and their IDs. |
| Rerun | The same calibration proposed one cue and added zero rows. |
| Export | The browser downloaded `basketball-shots.csv` with the two resolved rows in timestamp order. |
| Browser errors | Zero runtime errors and zero observed API responses with HTTP status 400 or higher in the passing run. |

The [technical report](technical-report.md) describes the earlier frozen package: it passed 69 automated tests and, separately, completed a nine-attempt walkthrough on Vansh’s own private practice footage. The two-reviewer study is designed and planned next; human timing and accuracy results are unavailable.

## Reproduce the browser check

From the checkout root, install dependencies as in the [README](../README.md). The commands below also use Node.js, npm, and Google Chrome. Choose a new data directory if you have run the check before.

```sh
mkdir -p output/playwright
uv run --locked python -B launch.py --port 8923 --data ./local-data-browser-qa
```

In another terminal at the checkout root, run the acceptance script against that listener.

```sh
npx --yes --package @playwright/cli playwright-cli -s=stat-builder-v1 open http://127.0.0.1:8923/ --browser=chrome
npx --yes --package @playwright/cli playwright-cli -s=stat-builder-v1 run-code --filename scripts/browser-acceptance.js
npx --yes --package @playwright/cli playwright-cli -s=stat-builder-v1 close
```

The script prints the assertion results and saves synthetic screenshots and the exported CSV under `output/playwright/`.

## Additional Linux browser check, December 2026

Run by Claude (AI assistant) on Ubuntu 24.04 x86_64 with Python 3.13.18 and dependencies installed from `uv.lock`, and FFmpeg from the system packages.

Where each check ran:

- **Fresh clone, December 17, 2026.** A new clone of the public repository at commit c938c4c with this documentation update applied as a patch, nothing else changed. In that clone: every file matched `SHA256SUMS.txt`, `launch.py --verify` reported `v1.0.0-prototype.1 verified`, the full suite passed **70 tests** with the same single Starlette deprecation warning, and the browser acceptance script in this page's reproduction section returned **PASS** in headless Chrome 158: 2 attempts, 1 made, 1 missed, 50.0% FG, rerun added zero rows, reload preserved both rows, the CSV held the two resolved rows, zero browser errors and zero observed API responses with HTTP status 400 or higher.
- **Working copy, December 16, 2026.** The copy in which this update was prepared (the same commit, with the documentation edits in progress). The same browser script, run there with the same result, saved the two screenshots in `docs/assets/`. They show the synthetic clip only.

The repository's automatic checks already run the source check and the test suite on Ubuntu on every push. This run adds the browser check on Linux. The commands and their output are in [receipts/linux-browser-check-2026-12-16.md](receipts/linux-browser-check-2026-12-16.md). It is a software and workflow check on the synthetic fixture and adds no evidence about real footage.

## Automated acceptance is not human validation

Every check on this page is automated acceptance: scripts and tests confirming that the software behaves as designed. The browser checks above, on macOS and on Linux, used the synthetic clip only. The earlier package's 69 automated tests and its separate nine-attempt walkthrough on Vansh's own private practice footage are reported in the [technical report](technical-report.md); they were run before this page's checks and are not repeated here. None of it is human validation. No measured comparison of assisted review against logging by hand has been run with reviewers, and no accuracy or time-saving figure is claimed. That measured check is the first item of the [roadmap](../ROADMAP.md).
