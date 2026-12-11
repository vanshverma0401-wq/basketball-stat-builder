# Basketball Stat Builder

Basketball Stat Builder is a local, human-assisted shot-review and statistics prototype for single-hoop practice video. It was developed collaboratively with AI assistance. Vansh directed the project and provided his own practice footage for private acceptance. Codex and ChatGPT assisted with implementation, test automation, evidence checks, and documentation. [Contributions](../CONTRIBUTIONS.md)

## How a review works

1. Import a clip and play it in the browser. For assistance, mark the center of the hoop and run a scan to queue candidate moments.
2. Inspect the release and rim views. Move a cue to the observed release frame or add an attempt directly from the video.
3. Confirm made or missed, then assign a scoring category, point value, and optional shot tag where the video supports them.
4. Check the saved shot log and box score. Review the whole clip so that uncued attempts are included.

The best setting for suggestions is a steady, square-pixel portrait view with one rim visible throughout the clip. Keep the gather, release, flight, rim, and outcome in view. Manual review remains available when the footage falls outside the supported setting.

## Evidence and limits

Historical browser acceptance on a private practice clip ended with **9 attempts, 6 makes, 3 misses, and 0 pending**. The session included 7 cue corrections and 2 manual additions. A repeat scan added 0 rows, and reload restored the saved log. That original V1 test suite reported **69 passing tests**. [Technical report](technical-report.md)

The two-reviewer workflow study is designed and planned next. Human timing and accuracy results are unavailable. The learned tracker is an experimental extension outside this prototype release. The release includes an original synthetic fixture for replaying the public workflow. [Launch and review instructions](../README.md)
