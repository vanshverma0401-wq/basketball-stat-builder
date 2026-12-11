// Run this Playwright CLI function from the checkout root on an empty app store.
async (page) => {
  const fixture = "tests/fixtures/synthetic-portrait-review.mp4";
  const output = "output/playwright";
  const film = page.locator("#film-video");
  const queue = page.locator("#review-queue");
  const browserErrors = [];
  const failedAPI = [];
  let phase = "opening an empty store";

  function requireResult(condition, label) {
    if (!condition) throw new Error(label);
  }

  function equal(actual, expected, label) {
    requireResult(JSON.stringify(actual) === JSON.stringify(expected),
      `${label}. Observed ${JSON.stringify(actual)}. Expected ${JSON.stringify(expected)}.`);
  }

  async function request(path) {
    const response = await page.request.get(new URL(path, page.url()).href);
    requireResult(response.ok(), `Read failed for ${path} with HTTP ${response.status()}`);
    return response;
  }

  async function observe(method, path, action) {
    const [response] = await Promise.all([
      page.waitForResponse(response => response.request().method() === method &&
        new URL(response.url()).pathname === path, { timeout: 30000 }),
      action(),
    ]);
    requireResult(response.ok(), `${method} ${path} returned HTTP ${response.status()}`);
    return response;
  }

  async function scan(boardPath) {
    await page.locator("#open-suggestions").click();
    await page.locator("#rim-x").fill("0.5");
    await page.locator("#rim-y").fill("0.4375");
    const response = await observe("POST", `${boardPath}/suggestions`,
      () => page.locator("#run-suggestions").click());
    await page.locator("#suggestion-dialog").waitFor({ state: "hidden" });
    return response.json();
  }

  async function screenshot(name, marker) {
    await marker.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${output}/${name}.png` });
  }

  async function selectExactFrame(locator, attribute, time) {
    const times = await locator.evaluateAll((buttons, attribute) =>
      buttons.map(button => Number(button.getAttribute(attribute))), attribute);
    const match = times.findIndex(value => Math.abs(value - time) < 0.00001);
    if (match < 0) return false;
    await locator.nth(match).click();
    return true;
  }

  page.on("pageerror", error => browserErrors.push(error.message));
  page.on("response", response => {
    const path = new URL(response.url()).pathname;
    if (path.startsWith("/api/") && response.status() >= 400) {
      failedAPI.push([response.request().method(), path, response.status()]);
    }
  });
  await page.setViewportSize({ width: 1360, height: 900 });
  try {
    await page.locator("#open-upload").waitFor();
    equal((await (await request("/api/videos")).json()).videos, [], "Store begins empty");

    phase = "uploading the original synthetic fixture";
    const upload = await observe("POST", "/api/videos",
      () => page.locator("#video-file").setInputFiles(fixture));
    equal(upload.status(), 201, "Browser accepted the clip");
    const { video } = await upload.json();
    equal(video.title, "synthetic-portrait-review.mp4", "Synthetic clip title");
    const boardPath = `/api/videos/${video.id}`;
    await page.waitForFunction(() => document.querySelector("#film-video").readyState >= 2);
    const media = await film.evaluate(node => [node.videoWidth, node.videoHeight, node.duration]);
    equal(media, [288, 512, 7], "Imported native geometry and duration");

    phase = "finding an actual candidate through the Suggestions dialog";
    const firstScan = await scan(boardPath);
    equal([firstScan.suggestions.proposed, firstScan.suggestions.added], [1, 1], "Genuine first scan");
    equal([firstScan.stats.attempts, firstScan.stats.pending], [0, 0], "Unreviewed suggestion does not count toward confirmed or pending field goals");
    const [cue] = firstScan.shots;
    requireResult(cue.source === "model" && cue.status === "candidate" && cue.outcome === "unknown" &&
      Math.abs(cue.time_seconds - 2) <= 1 && Math.abs(cue.time_seconds - 2) > 0.001,
      "A real unresolved and correctable cue was generated for the first trajectory");

    phase = "playing all seven seconds at 1× and seeking with the timeline";
    await page.locator("#review-full-clip").click();
    await page.waitForFunction(() => document.querySelector("#film-video").currentTime >= 1);
    await screenshot("01-playing", film);
    await page.waitForFunction(() => document.querySelector("#film-video").ended, undefined, { timeout: 15000 });
    const playback = await film.evaluate(node => ({
      playbackRate: node.playbackRate,
      ranges: Array.from({ length: node.played.length }, (_, i) => [node.played.start(i), node.played.end(i)]),
    }));
    equal(playback, { playbackRate: 1, ranges: [[0, 7]] }, "Continuous normal playback");
    const track = page.locator("#timeline-track");
    const trackSize = await track.boundingBox();
    requireResult(trackSize && trackSize.width > 0, "Timeline is visible and measurable");
    await track.click({ position: { x: Math.round(trackSize.width * 5 / 7), y: Math.round(trackSize.height / 2) } });
    await page.waitForFunction(() => {
      const video = document.querySelector("#film-video");
      return !video.seeking && Math.abs(video.currentTime - 5) < .035;
    });
    const soughtTime = await film.evaluate(node => node.currentTime);

    phase = "selecting the measured synthetic release frame and resolving the cue";
    await page.locator("#live-shot-kind").selectOption("field_goal");
    await page.locator("#live-shot-points").selectOption("2");
    await page.locator("#live-shot-tag").selectOption("other");
    await page.locator("#review-queue-open").click();
    const evidenceResponse = await observe("POST", `${boardPath}/queue-evidence`,
      () => page.locator("#review-queue-load").click());
    const evidence = await evidenceResponse.json();
    equal(evidence.cards.length, 1, "Queue loaded evidence for the one model row");
    const card = queue.locator(`.queue-card[data-shot-id="${cue.id}"]`);
    await card.locator("img").first().waitFor();
    const made = card.locator('[data-queue-action="made"]');
    requireResult(await made.isDisabled(), "Queue requires a frame before recording a make");
    const selectedInQueue = await selectExactFrame(card.locator("[data-queue-frame]"), "data-queue-frame", 2);
    if (!selectedInQueue) {
      await card.locator('[data-queue-action="inspect"]').click();
      const strip = page.locator('#outcome-strip[data-view="release"][data-release-state="ready"]');
      await strip.waitFor();
      const frames = strip.locator("[data-release-seconds]");
      if (!await selectExactFrame(frames, "data-release-seconds", 2)) {
        const coarseTimes = await frames.evaluateAll(buttons =>
          buttons.map(button => Number(button.getAttribute("data-release-seconds"))));
        requireResult(coarseTimes.length, "The release strip displays coarse frame choices");
        const nearest = coarseTimes.reduce((best, time, i) =>
          Math.abs(time - 2) < Math.abs(coarseTimes[best] - 2) ? i : best, 0);
        await frames.nth(nearest).click();
        await page.locator("#release-strip-neighbors").click();
        await strip.waitFor();
        requireResult(await selectExactFrame(frames, "data-release-seconds", 2),
          "Native synthetic frame at 2.000 s is selectable");
      }
      await page.locator("#review-queue-drill-return").click();
    }
    equal(Number(await card.getAttribute("data-queue-selected")), 2, "Explicit release selection");
    await screenshot("02-queue-selection", card);
    const correction = await observe("PATCH", `${boardPath}/shots/${cue.id}`, () => made.click());
    const guard = await correction.request().allHeaders();
    equal([guard["x-explicit-cue-selection"], guard["x-expected-cue-time"], guard["x-expected-cue-revision"]],
      ["1", String(cue.bookmark_anchor_time), String(cue.bookmark_revision)], "Cue identity and revision guards");
    requireResult(guard["idempotency-key"], "Linked correction has a retry key");
    const corrected = await correction.json();
    const [first] = corrected.shots;
    equal([corrected.shots.length, first.id, first.time_seconds, first.outcome, first.status, first.points],
      [1, cue.id, 2, "made", "confirmed", 2], "Correction retains the model row and sets a made 2PT");

    phase = "adding the uncued synthetic miss through the ordinary editor";
    await page.locator("#review-queue-close").click();
    await page.locator("#live-stop").click();
    await page.locator("#add-shot").click();
    await page.locator("#shot-time").fill("5");
    await page.locator("#shot-kind").selectOption("field_goal");
    await page.locator("#shot-outcome").selectOption("missed");
    await page.locator("#shot-points").selectOption("3");
    await page.locator("#shot-tag").selectOption("other");
    const addition = await observe("POST", `${boardPath}/shots`, () => page.locator("#save-shot").click());
    equal(addition.status(), 201, "Manual miss created a separate row");
    const completed = await addition.json();
    const [linked, manual] = completed.shots;
    equal(linked, first, "Manual entry preserved the earlier correction");
    equal([completed.shots.length, manual.source, manual.time_seconds, manual.outcome, manual.status, manual.points],
      [2, "manual", 5, "missed", "confirmed", 3], "The second release is a distinct manually recorded 3PT miss");
    const stats = completed.stats;
    equal([stats.attempts, stats.made, stats.missed, stats.pending, stats.fg_pct,
      stats.twos.made, stats.twos.attempts, stats.threes.made, stats.threes.attempts],
      [2, 1, 1, 0, 50, 1, 1, 0, 1], "Resolved shot totals and point-value splits");

    phase = "rerunning, reloading, and checking visibly persisted totals";
    const rerun = await scan(boardPath);
    equal([rerun.suggestions.proposed, rerun.suggestions.added], [1, 0], "Rerun suppressed its duplicate");
    equal(rerun.shots, completed.shots, "Rerun kept both exact rows");
    equal(rerun.stats, completed.stats, "Rerun kept statistics");
    await page.reload();
    await page.waitForFunction(id => document.querySelector("#video-select").value === id &&
      document.querySelector("#film-video").readyState >= 2, video.id);
    const persisted = await (await request(boardPath)).json();
    equal(persisted.shots, completed.shots, "Reload persisted both exact IDs, timestamps and outcomes");
    equal(persisted.stats, completed.stats, "Reload persisted statistics");
    const displayed = await page.evaluate(() => Object.fromEntries(
      ["attempts", "made", "missed", "pending", "fg-pct", "twos", "threes"].map(id =>
        [id, document.getElementById(id).textContent.trim()])));
    equal(displayed, { attempts: "2", made: "1", missed: "1", pending: "0", "fg-pct": "50.0",
      twos: "1 / 1", threes: "0 / 1" }, "Displayed stats matched after reload");
    await screenshot("03-reloaded", page.locator("#stats-heading"));

    phase = "downloading a CSV through the normal UI";
    const exportPath = `${boardPath}/export.csv`;
    const exportLink = page.locator("#export-shots");
    requireResult(await exportLink.isVisible(), "Export link is visible for the active clip");
    equal(new URL(await exportLink.getAttribute("href"), page.url()).pathname, exportPath, "Export targets active clip");
    const downloadPromise = page.waitForEvent("download", { timeout: 10000 });
    await exportLink.click();
    const download = await downloadPromise;
    requireResult(!(await download.failure()), "Browser completed a real download");
    equal(download.suggestedFilename(), "basketball-shots.csv", "Browser received the CSV filename");
    await download.saveAs(`${output}/basketball-shots.csv`);
    const csvResponse = await request(exportPath);
    requireResult(csvResponse.headers()["content-type"].startsWith("text/csv"), "Server supplied CSV media type");
    const csv = (await csvResponse.text()).trim().split(/\r?\n/).map(line => line.split(","));
    equal(csv[0], ["time_seconds", "kind", "outcome", "points", "tag"], "CSV column names");
    const csvRows = csv.slice(1).map(([time, ...columns]) => [Number(time), ...columns]);
    equal(csvRows, [[2, "field_goal", "made", "2", "other"], [5, "field_goal", "missed", "3", "other"]],
      "Both exact resolved rows appear in the export");
    equal(browserErrors, [], "No browser runtime errors");
    equal(failedAPI, [], "No failed app requests");
    return { result: "PASS", browser: await page.evaluate(() => navigator.userAgent), media, playback, soughtTime,
      modelCueSeconds: cue.time_seconds, selectedReleaseSeconds: first.time_seconds, correctedIdPreserved: first.id === cue.id,
      unlinkedReleaseSeconds: manual.time_seconds, stats: displayed, rerun: { proposed: 1, added: 0 },
      reloadPreservedRows: true, exportFilename: download.suggestedFilename(), csvRows, browserErrors, failedAPI };
  } catch (error) {
    await page.screenshot({ path: `${output}/failure.png` });
    throw new Error(`${phase}: ${error.message}`);
  }
}
