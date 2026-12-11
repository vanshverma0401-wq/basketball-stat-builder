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
| Browser errors | Zero runtime errors and zero failed app requests in the passing run. |

The 69-test result and nine-attempt review in the [technical report](technical-report.md) refer to the earlier frozen acceptance on Vansh’s own practice footage. The two-reviewer study is designed and planned next; human timing and accuracy results are unavailable.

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
