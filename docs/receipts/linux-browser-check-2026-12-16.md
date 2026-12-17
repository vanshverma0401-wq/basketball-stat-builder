# Receipt: additional Linux browser check, December 16–17, 2026

Run by Claude (AI assistant). The commands below were run on December 17, 2026 in a fresh clone of the public repository at commit c938c4c with this documentation update applied as a patch, nothing else changed. The two screenshots in `docs/assets/` were saved on December 16 by the same browser script in the working copy where the update was prepared (same commit, documentation edits in progress), with the same result. This is automated acceptance on the bundled synthetic clip. It is not human validation and says nothing about real footage.

## Environment

- Ubuntu 24.04, x86_64, glibc 2.39
- Python 3.13.18 with dependencies installed from `uv.lock` (`uv sync --locked --python 3.13`)
- FFmpeg 6.1.1 from the system packages
- Google Chrome for Testing 158.0.8127.88, headless, driven by `@playwright/cli` on Node.js 22.23.5

## Commands and output

```text
$ sha256sum --strict -c SHA256SUMS.txt
(every listed file: OK)

$ uv run --locked python -B launch.py --verify
v1.0.0-prototype.1 verified | manifest SHA-256 6cb8cd89db8eca905819ab798c06485d7619a44ea8d7ea0680589b3831aa15a7

$ BASKETBALL_DATA_DIR=<temporary folder> uv run --locked python -B -m pytest -q -p no:cacheprovider
70 passed, 1 warning

$ uv run --locked python -B launch.py --port 8923 --data ./local-data-browser-qa
$ npx --yes --package @playwright/cli playwright-cli -s=stat-builder-v1 open http://127.0.0.1:8923/ --browser=chrome
$ npx --yes --package @playwright/cli playwright-cli -s=stat-builder-v1 run-code --filename scripts/browser-acceptance.js
{"result":"PASS","browser":"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/158.0.0.0 Safari/537.36","media":[288,512,7],"playback":{"playbackRate":1,"ranges":[[0,7]]},"soughtTime":5.003409,"modelCueSeconds":2.177,"selectedReleaseSeconds":2,"correctedIdPreserved":true,"unlinkedReleaseSeconds":5,"stats":{"attempts":"2","made":"1","missed":"1","pending":"0","fg-pct":"50.0","twos":"1 / 1","threes":"0 / 1"},"rerun":{"proposed":1,"added":0},"reloadPreservedRows":true,"exportFilename":"basketball-shots.csv","csvRows":[[2,"field_goal","made","2","other"],[5,"field_goal","missed","3","other"]],"browserErrors":[],"failedAPI":[]}
```

The one warning is the Starlette TestClient deprecation notice. The script's result line records: 2 attempts, 1 made, 1 missed, 0 pending, 50.0% FG; the rerun proposed one cue and added zero rows; a reload preserved both rows; the exported CSV held the two resolved rows; `browserErrors` is empty, and `failedAPI` is empty, meaning no API response had HTTP status 400 or higher.
