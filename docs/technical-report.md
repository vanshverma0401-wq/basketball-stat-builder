# Basketball Stat Builder V1 technical report

## Local workflow and architecture

A FastAPI service delivers the browser interface, clip media, evidence frames, and review operations on a loopback address. FFmpeg normalizes uploaded media to H.264 for playback. SQLite stores clips, timestamped attempts, review states, and the information needed to handle retried edits. Each checkout can use a separate data directory.

For an assisted review, a person calibrates one fixed hoop on a portrait clip. The V1 suggestion program uses image motion around the calibrated rim and tests trajectory evidence to queue likely shot moments. The application checks that the cue packet matches the actual playback file before importing it. The queue gives the reviewer release and rim views. A reviewer can correct a cue to an observed frame, resolve the outcome, or make an unlinked manual entry. A same-rim rerun preserves reviewed rows. Field-goal totals include confirmed field-goal rows, with 2-point, 3-point, and unassigned point values grouped separately. Free throws have their own tally.

## Provenance and reproduction

The public prototype derives from the verified local snapshot `v1.0.0-local`, whose source manifest has SHA-256 `d935c63345a8f5ed7cb486b792346dbfc5b873a697bffdd98ea61ac9fa79ad53`. The public source manifest and repository history describe the exported tree. The public package includes its launcher, dependency lock, synthetic fixture, and automated tests. Follow the [README](../README.md) for the public launch commands and qualification results.

For a reproducible review, start with an empty data directory, upload through the normal browser interface, and verify that playback opens before interacting with the queue. Use the displayed frame clock when registering the release. Scan once, resolve a cue, add a separate attempt, and compare the log and tally after reload and a repeat scan. Keep the fixture, browser and FFmpeg versions, rim location, and expected final rows with the acceptance record.

## Historical practice-clip acceptance

The original V1 was tested end to end in Chrome by an automated browser session from an empty database using the normal uploader on a private practice clip lasting 34 seconds, drawn from Vansh’s own practice footage. The session played the complete imported video at 1×, corrected 7 linked cues to observed release frames, and manually added 2 uncued misses. Chrome displayed these saved results.

| Attempts | Made | Missed | Pending | Field-goal percentage |
| ---: | ---: | ---: | ---: | ---: |
| 9 | 6 | 3 | 0 | 66.7% |

A same-rim rerun produced 7 proposals and added 0 rows. Reload restored the same nine row IDs, selected timestamps, outcomes, 2-point assignments and manual tags. The historical package reported 69 passing automated tests. A separate historical synthetic category check saved a made 2-point dunk, a missed 3-point attempt, and a made free throw and verified their separate scoring splits after reload.

The private walkthrough excerpt shows three of the reviewed attempts, with two makes and one miss. In the full source comparison, the detector queued eight of the nine attempts when it read the pre-import fixture directly. It queued seven through the ordinary upload pipeline. A controlled lossy H.264 encode lost one cue even while retaining the original frame timestamps. This comparison applies to that clip and rim calibration. Fresh public synthetic acceptance describes application behavior on its own fixture.

## Research status and operating limits

The reviewer should play the entire clip and confirm each release and outcome. Occlusion, small or blurred balls, camera movement, a cropped shooting side, and low-angle or compact underhand releases can affect the scan. Treat displayed times as the clock of the imported playback file. Transcoding can change the pixels and timing used by the cue generator.

A workflow-only study for two reviewers is designed and planned next. Each reviewer is to review four previously exposed practice clips, using manual review for two and assisted review for two, with the other reviewer assigned the complementary modes. Practice and scoring were prepared separately. An independent validation set of suitable new recordings has yet to be established. Human agreement and time-saving estimates remain unmeasured.

The learned tracker is a separate experimental extension. The prototype uses the frozen V1 suggestion path and supports explicit human review. Publication establishes a reproducible local prototype and records the limits of its acceptance evidence.
