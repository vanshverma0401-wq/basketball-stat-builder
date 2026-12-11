"use strict";

const $ = (id) => document.getElementById(id);
const video = $("film-video");
const videoSelect = $("video-select");
const upload = $("open-upload");
const editor = $("shot-editor");
const form = $("shot-form");
const timeInput = $("shot-time");
const assistDialog = $("suggestion-dialog");
const assistForm = $("suggestion-form");
const rimPreview = $("rim-preview");
const rimFrame = $("rim-frame");
const rimX = $("rim-x");
const rimY = $("rim-y");
const stripPanel = $("outcome-strip");
const stripFrames = $("outcome-strip-frames");
const releaseFrames = $("release-strip-frames");
const stripZoom = $("outcome-strip-zoom");
const stripRimForm = $("outcome-strip-rim-form");
const defaultRim = [.5, .45];
let stripRequestId = 0;
const fieldNames = ["shot-time", "shot-kind", "shot-outcome", "shot-points", "shot-tag", "use-playhead"];
const videoKey = "basketball-stat-builder-video";
const pendingKey = (id) => "basketball-stat-builder-pending-" + id;
const livePendingKey = (id) => "basketball-stat-builder-playback-pending-" + id;
const liveUndoObservedKey = (id) => "basketball-stat-builder-observed-undo-" + id;
const reviewQueueKey = (id) => "basketball-stat-builder-queue-" + id;
const rimKey = (id) => "basketball-stat-builder-rim-" + id;
const statusLabels = { confirmed: "Confirmed", candidate: "Suggestion", dismissed: "Dismissed" };
const sourceLabels = { fixture: "Manual fixture", model: "Model suggestion", manual: "Manual" };
const outcomeLabels = { made: "Make", missed: "Miss", unknown: "Needs review" };
const tagLabels = { layup: "Layup", dunk: "Dunk", jump: "Jump shot", other: "Other" };
const liveCueActions = ["live-made", "live-missed", "live-dismiss"];
const liveTypeFields = ["live-shot-kind", "live-shot-points", "live-shot-tag"];
const state = {
  videos: [], video: null, shots: [], stats: null,
  selection: null, seekTime: null, draft: null, filter: "all",
  busy: false, saving: false, suggesting: false, rimInitialTime: 0, rimVideoFailed: false,
  cueReview: false, cuePlayback: null, liveReview: null, outcomeInspection: null,
  evidenceStrip: null, evidenceRim: null
};

class RequestError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

function getStored(storage, key) {
  try {
    return window[storage].getItem(key);
  } catch {
    return null;
  }
}

function setStored(storage, key, value) {
  try {
    if (value === null) window[storage].removeItem(key);
    else window[storage].setItem(key, value);
  } catch {
    // Persistence is optional when the browser disallows web storage.
  }
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    let message = data?.detail;
    if (Array.isArray(message)) message = message.map((item) => item.msg).join(" ");
    throw new RequestError(typeof message === "string" ? message : "The local server could not complete this request.", response.status);
  }
  if (!data) throw new Error("The local server returned an unreadable response.");
  return data;
}

function displayMessage(id, message = "") {
  $(id).textContent = message;
  $(id).hidden = !message;
}

function clock(seconds, precise = false) {
  const total = Math.max(0, Math.round((Number(seconds) || 0) * 100));
  const minutes = Math.floor(total / 6000);
  const second = String(Math.floor(total / 100) % 60).padStart(2, "0");
  const hundredths = String(total % 100).padStart(2, "0");
  return minutes + ":" + second + (precise ? "." + hundredths : "");
}

function create(type, className, value) {
  const item = document.createElement(type);
  item.className = className;
  if (value !== undefined) item.textContent = value;
  return item;
}

function createButton(className, label, handler) {
  const button = create("button", className, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function clipDuration() {
  return state.video ? Number(state.video.duration) : 0;
}

function videoPath(id) {
  return "/api/videos/" + encodeURIComponent(id);
}

function writeShot(videoId, shotId, body, idempotencyKey, guard) {
  const url = videoPath(videoId) + "/shots" + (shotId ? "/" + encodeURIComponent(shotId) : "");
  const headers = { "Content-Type": "application/json" };
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  if (guard?.expectedCueTime !== undefined) headers["X-Expected-Cue-Time"] = String(guard.expectedCueTime);
  if (guard?.expectedCueRevision !== undefined) headers["X-Expected-Cue-Revision"] = String(guard.expectedCueRevision);
  if (guard?.explicitCueSelection) headers["X-Explicit-Cue-Selection"] = "1";
  if (guard?.undoBookmarkKey) headers["X-Undo-Bookmark-Key"] = guard.undoBookmarkKey;
  if (guard?.undoCreationKey) headers["X-Undo-Creation-Key"] = guard.undoCreationKey;
  return api(url, { method: shotId ? "PATCH" : "POST", headers, body: JSON.stringify(body) });
}

function refreshVideoSelect() {
  videoSelect.replaceChildren();
  for (const item of state.videos) {
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = item.title + (item.is_fixture ? " · Fixture" : "");
    videoSelect.append(option);
  }
  if (state.video) videoSelect.value = state.video.id;
  videoSelect.hidden = !state.videos.length;
}

function setBusy(value) {
  state.busy = value;
  refreshControls();
}

function refreshControls() {
  const locked = state.busy || state.saving || state.suggesting;
  const live = state.liveReview;
  const hasCue = Boolean(nextModelCue());
  upload.disabled = locked;
  videoSelect.disabled = locked;
  $("add-shot").disabled = locked || !state.video || !!state.draft?.pending || Boolean(live?.pending);
  $("open-suggestions").disabled = locked || !state.video || Boolean(state.draft || live);
  const review = $("review-suggestions");
  review.hidden = !hasCue;
  review.disabled = locked || Boolean(state.draft || live?.pending);
  const fullReview = $("review-full-clip");
  fullReview.hidden = !hasCue || Boolean(live);
  fullReview.disabled = locked || Boolean(state.draft);
  $("start-manual-review").hidden = !state.video || Boolean(live);
  $("start-manual-review").disabled = locked || Boolean(state.draft);
  $("shot-filter").disabled = !state.video;
  $("counted-shots").disabled = !state.video;
  const rim = $("outcome-strip-rim-set");
  rim.hidden = !state.video;
  rim.disabled = locked;
  for (const button of $("splits").querySelectorAll("button")) button.disabled = !state.video;
  refreshLiveReview();
}

function renderMedia() {
  if (!state.video) return;
  const info = state.video;
  $("film-name").textContent = info.title;
  $("fixture-mark").hidden = !info.is_fixture;
  $("film-duration").textContent = clock(info.duration);
  $("film-duration").hidden = false;
  $("timeline-end").textContent = clock(info.duration);
  $("timeline").hidden = false;
  video.hidden = false;
  $("film-empty").hidden = true;
  video.src = info.url;
  video.setAttribute("aria-label", "Review footage: " + info.title);
  const exportShots = $("export-shots");
  exportShots.href = videoPath(info.id) + "/export.csv";
  exportShots.hidden = false;
  $("shot-filters").hidden = false;
  updatePlayhead();
}

function present(data) {
  const switched = state.video?.id !== data.video.id;
  if (switched) {
    closeReviewQueue(state.liveReview);
    closeEvidenceStrip();
    showEvidenceRimForm(false);
    state.evidenceRim = storedRim(data.video.id);
    closeOutcome({ render: false });
    stopCuePlayback();
    state.cueReview = false;
    state.liveReview = null;
    state.selection = null;
    state.draft = null;
    state.filter = "all";
    state.seekTime = null;
    editor.hidden = true;
  }
  state.video = data.video;
  state.shots = [...data.shots].sort((a, b) => a.time_seconds - b.time_seconds);
  state.stats = data.stats;
  const index = state.videos.findIndex((item) => item.id === data.video.id);
  if (index >= 0) state.videos[index] = data.video;
  else state.videos.unshift(data.video);
  setStored("localStorage", videoKey, String(data.video.id));
  refreshVideoSelect();
  if (switched) renderMedia();
  renderStats();
  renderShots();
  renderMarkers();
  if (switched) {
    recoverPendingDraft();
    if (!state.draft) recoverLiveReview();
  }
  refreshControls();
}

function renderStats() {
  const stats = state.stats;
  $("fg-pct").textContent = stats?.fg_pct == null ? "—" : (Math.round(stats.fg_pct * 10) / 10).toFixed(1);
  $("fg-pct-unit").hidden = stats?.fg_pct == null;
  $("fg-ratio").textContent = (stats?.made ?? 0) + " made / " + (stats?.resolved ?? 0) + " resolved";
  for (const key of ["attempts", "made", "missed", "pending"]) {
    $(key).textContent = stats?.[key] ?? 0;
  }
  for (const key of ["twos", "threes", "unknown"]) {
    const row = stats?.[key];
    const pending = row?.pending ? " · " + row.pending + " pending" : "";
    $(key).textContent = (row?.made ?? 0) + " / " + (row?.resolved ?? 0) + pending;
  }
}

function counts(shot) {
  return shot.status === "confirmed" && shot.kind === "field_goal";
}

function includesShot(shot) {
  switch (state.filter) {
    case "counted": return counts(shot);
    case "candidate": return shot.status === "candidate";
    case "dismissed": return shot.status === "dismissed";
    case "2pt": return counts(shot) && shot.points === 2;
    case "3pt": return counts(shot) && shot.points === 3;
    case "unknown-value": return counts(shot) && shot.points == null;
    default: return true;
  }
}

function renderShots() {
  const visible = state.shots.filter(includesShot);
  $("shot-count").textContent = state.filter === "all"
    ? state.shots.length + (state.shots.length === 1 ? " entry" : " entries")
    : visible.length + " of " + state.shots.length;
  $("shot-filter").value = state.filter;
  for (const button of $("splits").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.filter === state.filter));
  }
  $("counted-shots").setAttribute("aria-pressed", String(state.filter === "counted"));
  $("shots-empty").hidden = !!visible.length;
  if (!visible.length) {
    $("shots-empty").textContent = state.filter === "all"
      ? "Move to a release in the video, then add a shot."
      : "No shots match this filter.";
  }
  $("shot-table-wrap").hidden = !visible.length;

  const rows = document.createDocumentFragment();
  for (const shot of visible) {
    const row = document.createElement("tr");
    row.dataset.shotId = shot.id;
    row.classList.toggle("is-current", shot.id === state.selection);
    row.classList.toggle("is-dismissed", shot.status === "dismissed");

    const first = document.createElement("td");
    const release = createButton("shot-row-button release-button", clock(shot.time_seconds, true), () => selectShot(shot));
    release.setAttribute("aria-label", "Seek to release at " + clock(shot.time_seconds, true));
    if (shot.id === state.selection) release.setAttribute("aria-current", "true");
    first.append(release);

    const outcome = create("td", "shot-outcome", outcomeLabels[shot.outcome] ?? "Needs review");
    const type = create("td", "shot-kind", shot.kind === "free_throw" ? "Free throw" : shot.points == null ? "Unknown FG" : shot.points + "PT");
    if (shot.tag && tagLabels[shot.tag]) type.append(create("span", "shot-subtext", tagLabels[shot.tag]));
    const reviewStatus = create("td", "shot-status", statusLabels[shot.status]);
    if (shot.source !== "manual") reviewStatus.append(create("span", "shot-subtext", sourceLabels[shot.source]));
    const actions = create("td", "shot-edit");
    const edit = createButton("shot-row-button", "Edit", () => openEditor(shot));
    edit.setAttribute("aria-label", "Edit shot at " + clock(shot.time_seconds, true));
    actions.append(edit);
    row.append(first, outcome, type, reviewStatus, actions);
    rows.append(row);
  }
  $("shot-rows").replaceChildren(rows);
}

function renderMarkers() {
  const duration = clipDuration();
  const list = document.createDocumentFragment();
  for (const shot of state.shots) {
    const label = clock(shot.time_seconds, true) + ", " + outcomeLabels[shot.outcome] + ", " + statusLabels[shot.status];
    const button = createButton("timeline-marker", "", () => selectShot(shot));
    button.style.left = (duration ? Math.min(100, 100 * shot.time_seconds / duration) : 0) + "%";
    button.dataset.shotId = shot.id;
    button.dataset.status = shot.status;
    button.dataset.outcome = shot.outcome;
    button.title = label;
    button.setAttribute("aria-label", "Seek to " + label);
    if (state.selection === shot.id) button.setAttribute("aria-current", "true");
    list.append(button);
  }
  $("timeline-markers").replaceChildren(list);
}

function setSelected(id) {
  state.selection = id;
  for (const item of $("timeline-markers").children) {
    if (item.dataset.shotId === String(id)) item.setAttribute("aria-current", "true");
    else item.removeAttribute("aria-current");
  }
  for (const row of $("shot-rows").children) {
    const selected = row.dataset.shotId === String(id);
    row.classList.toggle("is-current", selected);
    const release = row.querySelector(".release-button");
    if (selected) release.setAttribute("aria-current", "true");
    else release.removeAttribute("aria-current");
  }
}

function updatePlayhead() {
  const position = state.seekTime ?? video.currentTime;
  const duration = clipDuration();
  $("playback-time").textContent = clock(position, true);
  $("playhead").style.left = (duration ? Math.min(100, 100 * position / duration) : 0) + "%";
}

function isPendingModelCue(shot) {
  return shot.source === "model" && shot.status === "candidate";
}

function nextModelCue() {
  return state.shots.find(isPendingModelCue);
}

function startCueReview() {
  const cue = nextModelCue();
  if (!cue || state.busy || state.saving || state.draft || state.liveReview?.pending) return;
  selectFilter("candidate");
  openEditor(cue, null, true);
  $("film-name").scrollIntoView({ block: "nearest", behavior: "instant" });
}

function stopCuePlayback() {
  if (!state.cuePlayback) return;
  state.cuePlayback = null;
  video.pause();
}

function cueEnd(shot) {
  return Math.min(clipDuration(), shot.time_seconds + 2.25);
}

function playCue() {
  const shot = state.draft?.shot;
  if (!state.cueReview || !shot || state.saving) return;
  const start = Math.max(0, shot.time_seconds - 1);
  seek(start);
  state.cuePlayback = { start, end: cueEnd(shot) };
  if (video.readyState >= 1) startCuePlayback();
}

function startCuePlayback() {
  const bounds = state.cuePlayback;
  video.play().catch(() => {
    if (state.cuePlayback !== bounds) return;
    displayMessage("notice", "Press play to watch the cue. You can still seek through the full video.");
  });
}

function selectShot(shot) {
  setSelected(shot.id);
  seek(shot.time_seconds);
}

function makeLiveReview(mode, pending = null) {
  return {
    mode, videoId: state.video.id, cueId: null, cueVersion: 0, undoId: null,
    pinnedId: null, cueOptionsFrom: null, correction: null,
    bookmarkPlan: null, bookmarkRevision: 0, undoRelease: null, undoObserved: storedObservedUndo(state.video.id),
    release: pending?.bookmarked ? pending.body.time_seconds : null, pending, queue: makeReviewQueue(state.video.id)
  };
}

function storedObservedUndo(videoId) {
  try {
    const receipt = JSON.parse(getStored("sessionStorage", liveUndoObservedKey(videoId)));
    return receipt && typeof receipt.key === "string" && Number.isFinite(receipt.release) &&
      state.shots.some((shot) => shot.id === receipt.shotId && shot.source === "manual" && shot.status === "confirmed")
      ? receipt : null;
  } catch {
    return null;
  }
}

function setObservedUndo(review, receipt) {
  review.undoObserved = receipt;
  setStored("sessionStorage", liveUndoObservedKey(review.videoId), receipt ? JSON.stringify(receipt) : null);
}

function recoverLiveReview() {
  const stored = getStored("sessionStorage", livePendingKey(state.video.id));
  if (!stored) return;
  try {
    const { mode, pending } = JSON.parse(stored);
    if (!["manual", "assisted"].includes(mode) || !pending?.body) return;
    state.liveReview = makeLiveReview(mode, pending);
    displayMessage("live-status", "The last save was interrupted. Retry the same decision.");
  } catch {
    // An unreadable browser entry cannot be retried.
  }
}

function beginLiveReview(mode) {
  if (!state.video || state.suggesting || state.busy || state.saving || state.draft || state.liveReview) return;
  if (mode === "assisted" && !nextModelCue()) return;
  recoverLiveReview();
  if (state.liveReview) {
    refreshControls();
    $("live-retry").focus({ preventScroll: true });
    return;
  }
  state.liveReview = makeLiveReview(mode);
  for (const id of liveTypeFields) $(id).selectedIndex = 0;
  displayMessage("notice");
  displayMessage("live-status");
  refreshControls();
  video.scrollIntoView({ block: "start", behavior: "instant" });
  const review = state.liveReview;
  $("live-heading").focus({ preventScroll: true });
  video.play().catch(() => {
    if (state.liveReview === review && !state.draft) {
      displayMessage("live-status", "Press play to review the clip.");
    }
  });
}

function leaveLiveReview() {
  const review = state.liveReview;
  if (!review) return;
  closeReviewQueue(review);
  closeEvidenceStrip();
  closeOutcome({ render: false });
  state.liveReview = null;
  if (state.selection === review.cueId) setSelected(null);
  refreshControls();
}

function livePositionReady() {
  return !state.draft && video.readyState >= 2 && !video.seeking && !video.ended && !video.error;
}

function currentLiveCue(review) {
  if (review.mode !== "assisted" || state.draft || video.error || video.readyState < 1) return null;
  if (state.outcomeInspection?.review === review && state.outcomeInspection.shotId) {
    return inspectedCue(state.outcomeInspection);
  }
  if (review.pinnedId) {
    return state.shots.find((shot) => shot.id === review.pinnedId && isPendingModelCue(shot)) ?? null;
  }
  if (!livePositionReady()) return null;
  const time = video.currentTime;
  const inWindow = (shot) => isPendingModelCue(shot) &&
    time >= Math.max(0, shot.time_seconds - 1) && time <= cueEnd(shot);
  return state.shots.find((shot) => shot.id === review.cueId && inWindow(shot)) ??
    state.shots.find(inWindow) ?? null;
}

function setLivePin(review, shotId) {
  if (review.pinnedId === shotId) return;
  review.pinnedId = shotId;
  review.correction = null;
  review.cueVersion += 1;
}

function refreshLiveCueSelect(review, locked) {
  const select = $("live-cue-select");
  if (review.cueOptionsFrom !== state.shots) {
    const cues = state.shots.filter(isPendingModelCue);
    const times = cues.map((shot) => clock(shot.time_seconds, true));
    select.replaceChildren(new Option("Follow playback", ""), ...cues.map((shot, index) => {
      const time = times[index];
      const first = times.indexOf(time);
      const last = times.lastIndexOf(time);
      const label = first === last ? time : time + " · " + (index - first + 1) + " of " + (last - first + 1);
      return new Option(label, shot.id);
    }));
    if (!cues.some((shot) => shot.id === review.pinnedId)) setLivePin(review, null);
    select.value = review.pinnedId ?? "";
    review.cueOptionsFrom = state.shots;
  }
  select.disabled = locked || select.options.length === 1;
}

function nearbyMarkedRelease(review, target) {
  if (!target || target.id !== review.pinnedId || review.release === null) return null;
  return Math.abs(review.release - target.time_seconds) <= 1 + 1e-9 ? review.release : null;
}

function bookmarkNeighbor(time, release) {
  return Number.isFinite(time) &&
    Math.abs(time - release) <= 1 + Number.EPSILON * Math.max(1, Math.abs(time), Math.abs(release));
}

function planBookmarkedRelease(review) {
  if (review.mode !== "assisted" || review.release === null) return null;
  const nearby = state.shots.filter((shot) => bookmarkNeighbor(shot.time_seconds, review.release) ||
    bookmarkNeighbor(shot.bookmark_anchor_time, review.release));
  if (!nearby.length) return null;
  const first = nearby[0];
  if (nearby.length !== 1 || first.bookmark_matchable !== true || !Number.isInteger(first.bookmark_revision) ||
      !isPendingModelCue(first) ||
      !bookmarkNeighbor(first.time_seconds, review.release) || (review.pinnedId && review.pinnedId !== first.id)) {
    return { kind: "choose" };
  }
  return { kind: "link", shotId: first.id, cueTime: first.time_seconds, cueRevision: first.bookmark_revision };
}

function setBookmarkPlan(review, plan = null) {
  review.bookmarkPlan = plan;
  review.bookmarkRevision += 1;
}

function markLiveRelease(review, time, expectedCue = null) {
  review.release = time;
  review.correction = null;
  review.cueVersion += 1;
  const plan = planBookmarkedRelease(review);
  setBookmarkPlan(review, expectedCue && plan?.shotId !== expectedCue ? { kind: "choose" } : plan);
  refreshLiveReview();
}

function currentBookmarkPlan(review) {
  const plan = review.bookmarkPlan;
  if (plan?.kind !== "link") return plan;
  const fresh = planBookmarkedRelease(review);
  if (fresh?.kind === "link" && fresh.shotId === plan.shotId && fresh.cueTime === plan.cueTime &&
      fresh.cueRevision === plan.cueRevision) return plan;
  setBookmarkPlan(review, { kind: "choose", stale: true });
  return review.bookmarkPlan;
}

function outcomeDuration() {
  return Number.isFinite(video.duration) ? Math.min(clipDuration(), video.duration) : clipDuration();
}

function cueOutcome(shot) {
  const evidence = shot?.evidence_time_seconds;
  const duration = outcomeDuration();
  if (!shot || !isPendingModelCue(shot) || !Number.isFinite(evidence) || evidence < 0 || evidence > duration) return null;
  const start = Math.max(0, evidence - .48);
  const end = Math.min(duration, evidence + 1.02);
  const anchor = shot.bookmark_anchor_time ?? shot.time_seconds;
  return {
    mode: "cue", shotId: shot.id, proposal: shot.time_seconds, revision: shot.bookmark_revision, evidence, start, end,
    flightStart: Math.min(start, Math.max(0, anchor - .12))
  };
}

function releaseOutcome(review, plan) {
  if (review.mode === "assisted") {
    const id = plan?.kind === "link" ? plan.shotId : review.pinnedId;
    const shot = id && state.shots.find((item) => item.id === id);
    if (shot && (review.release === null || bookmarkNeighbor(shot.time_seconds, review.release))) {
      const cue = cueOutcome(shot);
      if (cue) return cue;
    }
  }
  const release = review.release;
  if (release === null) return null;
  return { mode: "release", release, start: Math.max(0, release - .08), end: Math.min(outcomeDuration(), release + 2.4) };
}

function inspectedCue(inspection) {
  return state.shots.find((shot) => shot.id === inspection.shotId && isPendingModelCue(shot) &&
    shot.time_seconds === inspection.proposal && shot.bookmark_revision === inspection.revision &&
    shot.evidence_time_seconds === inspection.evidence) ?? null;
}

const queuePageSize = 4;
const queueBookmarkLimit = 100;
let reviewQueueRequestId = 0;

function makeReviewQueue(videoId) {
  let bookmarks = [];
  try {
    const stored = JSON.parse(getStored("sessionStorage", reviewQueueKey(videoId)));
    if (Array.isArray(stored)) bookmarks = stored.filter((mark) =>
      /^manual-[a-f0-9-]+$/.test(mark?.key) && Number.isFinite(mark.release) && mark.release >= 0 &&
      mark.release <= clipDuration()).slice(0, queueBookmarkLimit);
  } catch {
    // This browser session has no readable saved bookmarks.
  }
  return { open: false, page: 0, order: [], pageCards: [], cache: new Map(), skipped: new Set(), request: null, undo: null, bookmarks };
}

function noteReviewQueue(review, phase, detail = {}) {
  window.dispatchEvent(new CustomEvent("review-queue", { detail: {
    phase, videoId: review.videoId, mode: review.mode, ...detail
  }}));
}

function queueCardsFor(review) {
  const marks = review.queue.bookmarks.filter((mark) => !state.shots.some((shot) =>
    shot.id === mark.savedShot && shot.status === "confirmed"));
  const cues = review.mode === "assisted" ? state.shots.filter(isPendingModelCue).map((shot) => ({
    key: shot.id, shotId: shot.id, release: shot.bookmark_anchor_time ?? shot.time_seconds,
    proposal: shot.time_seconds, evidence: shot.evidence_time_seconds, revision: shot.bookmark_revision
  })) : [];
  return [...cues, ...marks].sort((a, b) => a.release - b.release || a.key.localeCompare(b.key));
}

function queueCardState(review, card) {
  if (card.shotId) {
    const shot = state.shots.find((item) => item.id === card.shotId);
    if (shot?.status === "confirmed") return shot.outcome;
    if (shot?.status === "dismissed") return "rejected";
    if (!inspectedCue(card)) return "changed";
  } else {
    const mark = review.queue.bookmarks.find((item) => item.key === card.key);
    if (!mark) return "removed";
    const saved = state.shots.find((shot) => shot.id === mark.savedShot && shot.status === "confirmed");
    if (saved) return saved.outcome;
  }
  return review.queue.skipped.has(card.key) ? "skipped" : "pending";
}

function updateQueueBookmarks(review) {
  setStored("sessionStorage", reviewQueueKey(review.videoId), JSON.stringify(review.queue.bookmarks));
}

function showQueueStatus(message = "") {
  $("review-queue-status").textContent = message;
}

function addQueueBookmark(review, seconds) {
  if (!queueControlsReady(review) || !Number.isFinite(seconds) || seconds < 0 || seconds > outcomeDuration()) return;
  const queue = review.queue;
  const existing = queue.bookmarks.find((mark) => Math.abs(mark.release - seconds) <= .001);
  if (existing) {
    const message = "This release is already in the queue.";
    if (queue.open) showQueueStatus(message);
    else displayMessage("live-status", message);
    return;
  }
  if (queue.bookmarks.length >= queueBookmarkLimit) {
    const message = "Remove an unused bookmark before adding more releases.";
    if (queue.open) showQueueStatus(message);
    else displayMessage("live-status", message);
    return;
  }
  const mark = { key: "manual-" + crypto.randomUUID(), release: seconds };
  queue.bookmarks.push(mark);
  updateQueueBookmarks(review);
  noteReviewQueue(review, "bookmark", { cardKey: mark.key, release: seconds });
  if (!queue.open) displayMessage("live-status", "Queued release at " + clock(seconds, true) + ".");
  else {
    queue.order.push(mark);
    queue.order.sort((a, b) => a.release - b.release || a.key.localeCompare(b.key));
    showReviewQueuePage(review, Math.floor(queue.order.indexOf(mark) / queuePageSize));
  }
}

function queueControlsReady(review) {
  return Boolean(review && review === state.liveReview && !review.pending && !state.saving &&
    !state.busy && !state.suggesting && !state.draft && !video.error);
}

function currentQueueCard(review, card) {
  return Boolean(review?.queue.open && review.queue.pageCards.includes(card) &&
    queueControlsReady(review) && queueCardState(review, card) === "pending");
}

function queueCardElement(review, card) {
  const row = create("article", "queue-card");
  row.dataset.queueKey = card.key;
  row.dataset.queueRelease = card.release;
  if (card.shotId) row.dataset.shotId = card.shotId;
  const meta = create("div", "");
  const title = create("h3", "", (card.shotId ? "Cue " : "Bookmark ") + clock(card.release, true));
  const status = create("p", "");
  const controls = create("div", "review-queue-actions");
  const actions = [["made", "Made"], ["missed", "Missed"], ["inspect", "Inspect"], ["zoom", "Zoom"], ["skip", "Skip"],
    card.shotId ? ["reject", "Reject"] : ["remove", "Remove"]];
  const buttons = Object.fromEntries(actions.map(([action, label]) => {
    const button = createButton("button", label, () => runQueueAction(review, card, action));
    button.dataset.queueAction = action;
    controls.append(button);
    return [action, button];
  }));
  meta.append(title, status, controls);
  const evidence = create("div", "queue-card-evidence");
  evidence.append(create("p", "", "Load this page to see the release and rim frames."));
  row.append(meta, evidence);
  return { row, status, evidence, buttons };
}

function refreshQueueCard(review, card, locked) {
  const stateLabel = queueCardState(review, card);
  const { row, status, buttons } = card.dom;
  row.dataset.queueResult = stateLabel;
  const saved = { made: "Saved make", missed: "Saved miss", rejected: "Rejected", removed: "Bookmark removed",
    changed: "Cue changed. Reopen the queue.", skipped: "Skipped" };
  const duplicate = card.selected !== undefined && state.shots.some((shot) => shot.status === "confirmed" &&
    shot.id !== card.shotId && Math.abs(shot.time_seconds - card.selected) <= .001);
  const outside = card.shotId && card.selected !== undefined && !bookmarkNeighbor(card.selected, card.release);
  const unresolved = card.shotId && inspectedCue(card)?.bookmark_matchable !== true;
  const text = saved[stateLabel] ?? (duplicate ? "An attempt is saved at this time."
    : outside ? "Use a frame within one second of the cue."
    : unresolved ? "Review this cue in the full editor."
    : card.selected === undefined ? "Choose the release frame" : "Release " + clock(card.selected, true));
  if (status.textContent !== text) status.textContent = text;
  for (const action of ["made", "missed"]) {
    buttons[action].disabled = locked || stateLabel !== "pending" || card.selected === undefined || duplicate || outside || unresolved;
  }
  for (const action of ["inspect", "reject", "remove"]) {
    if (buttons[action]) buttons[action].disabled = locked || stateLabel !== "pending" || (action === "reject" && unresolved);
  }
  buttons.zoom.disabled = !card.ready;
  buttons.zoom.setAttribute("aria-pressed", String(row.hasAttribute("data-queue-zoom")));
  buttons.skip.disabled = locked || !["pending", "skipped"].includes(stateLabel);
  const skipText = stateLabel === "skipped" ? "Keep for review" : "Skip";
  if (buttons.skip.textContent !== skipText) buttons.skip.textContent = skipText;
  if (card.selected !== undefined) row.dataset.queueSelected = card.selected;
  else delete row.dataset.queueSelected;
  for (const frame of row.querySelectorAll("[data-queue-frame]")) {
    frame.disabled = locked || stateLabel !== "pending";
    frame.setAttribute("aria-pressed", String(Number(frame.dataset.queueFrame) === card.selected));
  }
}

function refreshReviewQueue(review) {
  const queue = review?.queue;
  const board = $("review-queue");
  board.hidden = !queue?.open;
  if (!queue?.open) return;
  const locked = !queueControlsReady(review);
  const pending = queue.pageCards.filter((card) => queueCardState(review, card) === "pending");
  const missing = pending.filter((card) => !card.ready);
  const failed = missing.some((card) => card.error);
  board.dataset.queueState = queue.request ? "loading" : !missing.length ? "ready"
    : failed || pending.some((card) => card.ready) ? "partial" : "idle";
  board.setAttribute("aria-busy", String(Boolean(queue.request)));
  $("review-queue-kind").textContent = $("live-shot-kind").selectedOptions[0].textContent;
  $("review-queue-time").max = String(outcomeDuration());
  $("review-queue-prev").disabled = queue.page === 0;
  $("review-queue-next").disabled = queue.page >= Math.ceil(queue.order.length / queuePageSize) - 1;
  $("review-queue-page").textContent = (queue.page + 1) + " / " + Math.max(1, Math.ceil(queue.order.length / queuePageSize));
  $("review-queue-load").textContent = failed ? "Retry evidence" : "Load evidence";
  $("review-queue-load").disabled = locked || Boolean(queue.request) || !missing.length;
  $("review-queue-cancel").hidden = !queue.request;
  $("review-queue-add").disabled = locked;
  $("review-queue-add-marked").hidden = review.release === null;
  $("review-queue-add-marked").disabled = locked;
  $("review-queue-undo").hidden = !queue.undo;
  $("review-queue-undo").disabled = locked;
  $("review-queue-retry-save").hidden = !review.pending?.queueKey || state.saving;
  for (const card of queue.pageCards) refreshQueueCard(review, card, locked);
}

function stopQueueLoad(review) {
  const request = review.queue.request;
  if (!request) return;
  review.queue.request = null;
  request.controller.abort();
  noteReviewQueue(review, "cancel", { requestId: request.id });
}

function showReviewQueuePage(review, page) {
  const queue = review.queue;
  stopQueueLoad(review);
  queue.page = Math.max(0, Math.min(page, Math.ceil(queue.order.length / queuePageSize) - 1));
  const start = queue.page * queuePageSize;
  const current = queue.order.slice(start, start + queuePageSize);
  queue.pageCards = current.map((source) => {
    const previous = queue.cache.get(source.key);
    if (previous && previous.revision === source.revision) return previous;
    const card = { ...source };
    card.dom = queueCardElement(review, card);
    queue.cache.set(source.key, card);
    return card;
  });
  const retained = new Set(queue.order.slice(Math.max(0, start - queuePageSize), start + 2 * queuePageSize).map(({ key }) => key));
  for (const key of queue.cache.keys()) if (!retained.has(key)) queue.cache.delete(key);
  $("review-queue-cards").replaceChildren(...queue.pageCards.map((card) => card.dom.row));
  showQueueStatus(queue.order.length ? "" : "Queue an observed release to see it here.");
  refreshReviewQueue(review);
}

function openReviewQueue() {
  const review = state.liveReview;
  if (!review) return;
  if (!review.queue.open) {
    review.queue.open = true;
    review.queue.order = queueCardsFor(review);
    showReviewQueuePage(review, 0);
    noteReviewQueue(review, "open", { cardCount: review.queue.pageCards.length });
  }
  $("review-queue").scrollIntoView({ block: "start" });
  $("review-queue-heading").focus({ preventScroll: true });
}

function closeReviewQueue(review) {
  if (!review?.queue.open) return;
  stopQueueLoad(review);
  review.queue.open = false;
  if (state.evidenceStrip?.queueCard) closeEvidenceStrip();
  $("review-queue").hidden = true;
}

function selectQueueFrame(review, card, time) {
  if (!currentQueueCard(review, card)) return;
  card.selected = time;
  refreshQueueCard(review, card, false);
  noteReviewQueue(review, "select", { cardKey: card.key, shotId: card.shotId, release: time });
}

function renderQueueFrames(review, card, label, payload, selectable) {
  if (!validEvidenceFrames(payload?.frames, payload?.width, payload?.height)) throw new Error("Invalid queue images");
  const group = create("div", "");
  const frames = create("div", "queue-frames");
  frames.style.setProperty("--count", String(payload.frames.length));
  const images = [];
  for (const frame of payload.frames) {
    const image = document.createElement("img");
    const at = clock(frame.time_seconds, true);
    image.width = payload.width;
    image.height = payload.height;
    image.alt = label + " at " + at;
    image.src = "data:image/jpeg;base64," + frame.jpeg_base64;
    images.push(image);
    if (selectable) {
      const button = createButton("", "", () => selectQueueFrame(review, card, frame.time_seconds));
      button.dataset.queueFrame = frame.time_seconds;
      button.setAttribute("aria-label", "Use release at " + frame.time_seconds.toFixed(6) + " seconds");
      button.setAttribute("aria-pressed", "false");
      button.append(image, create("span", "", at));
      frames.append(button);
    } else {
      const figure = create("figure", "");
      figure.append(image, create("figcaption", "", at));
      frames.append(figure);
    }
  }
  group.append(create("span", "queue-evidence-label", label), frames);
  return { group, images };
}

async function loadReviewQueue() {
  const review = state.liveReview;
  if (!queueControlsReady(review) || !review.queue.open || review.queue.request) return;
  const queue = review.queue;
  const cards = queue.pageCards.filter((card) => queueCardState(review, card) === "pending" && !card.ready);
  if (!cards.length) return;
  const request = { id: ++reviewQueueRequestId, controller: new AbortController() };
  queue.request = request;
  const detail = { requestId: request.id, cardCount: cards.length };
  const stillCurrent = () => state.liveReview === review && queue.open && queue.request === request;
  const [x, y] = state.evidenceRim ?? defaultRim;
  noteReviewQueue(review, "request", detail);
  showQueueStatus("Loading evidence for this page…");
  refreshReviewQueue(review);
  try {
    const response = await api(videoPath(review.videoId) + "/queue-evidence", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: request.controller.signal,
      body: JSON.stringify({ x, y, cards: cards.map(({ key, release, evidence }) => ({ key, release, evidence })) })
    });
    if (!stillCurrent()) return;
    if (!Array.isArray(response.cards)) throw new Error("Missing evidence");
    let loaded = 0;
    await Promise.all(cards.map(async (card) => {
      const result = response.cards.find(({ key }) => key === card.key);
      try {
        const wide = renderQueueFrames(review, card, "Release", result?.wide, true);
        const rim = renderQueueFrames(review, card, "Rim", result?.rim, false);
        await Promise.all([...wide.images, ...rim.images].map((image) => image.decode()));
        if (!stillCurrent()) return;
        card.dom.evidence.replaceChildren(wide.group, rim.group);
        card.ready = true;
        card.error = false;
        loaded += 1;
      } catch {
        if (!stillCurrent()) return;
        card.error = true;
        card.dom.evidence.replaceChildren(create("p", "", result?.error ?? "Frames unavailable. Retry evidence or inspect this shot."));
      }
    }));
    if (!stillCurrent()) return;
    showQueueStatus(loaded === cards.length ? "" : "Some shots could not load. Retry their evidence or inspect them.");
    noteReviewQueue(review, "ready", { ...detail, loaded });
    if (loaded) requestAnimationFrame(() => requestAnimationFrame(() => {
      if (state.liveReview === review && queue.open && queue.pageCards.some((card) => cards.includes(card) && card.ready)) {
        noteReviewQueue(review, "presented", { ...detail, loaded });
      }
    }));
  } catch {
    if (!stillCurrent()) return;
    for (const card of cards) card.error = true;
    showQueueStatus("Evidence load failed. Retry this page or inspect a shot.");
    noteReviewQueue(review, "error", detail);
  } finally {
    if (stillCurrent()) {
      queue.request = null;
      refreshReviewQueue(review);
    }
  }
}

function runQueueAction(review, card, action) {
  if (!review.queue.open || !review.queue.pageCards.includes(card) || !queueControlsReady(review)) return;
  if (action === "zoom" && card.ready) {
    card.dom.row.toggleAttribute("data-queue-zoom");
    refreshQueueCard(review, card, false);
    return;
  }
  if (action === "skip" && ["pending", "skipped"].includes(queueCardState(review, card))) {
    if (!review.queue.skipped.delete(card.key)) review.queue.skipped.add(card.key);
    noteReviewQueue(review, "skip", { cardKey: card.key, shotId: card.shotId });
    refreshReviewQueue(review);
    return;
  }
  if (!currentQueueCard(review, card)) return;
  if (action === "remove" && !card.shotId) {
    const { queue } = review;
    queue.bookmarks = queue.bookmarks.filter((mark) => mark.key !== card.key);
    queue.order = queue.order.filter((item) => item.key !== card.key);
    updateQueueBookmarks(review);
    showReviewQueuePage(review, queue.page);
    return;
  }
  if (action === "inspect") {
    const shot = card.shotId && inspectedCue(card);
    const cue = shot && cueOutcome(shot);
    const spec = cue ? { ...cue, release: card.selected ?? card.release }
      : { mode: "bookmark", release: card.selected ?? card.release, evidence: Math.min(outcomeDuration(), card.release + 1.05) };
    openEvidenceStrip(spec, "review-queue-open", "release", card);
    if (state.evidenceStrip?.queueCard === card) $("outcome-strip").scrollIntoView({ block: "start" });
    return;
  }
  const guard = card.shotId && {
    expectedCueTime: card.release, expectedCueRevision: card.revision, explicitCueSelection: true
  };
  if (guard && (!Number.isInteger(card.revision) || inspectedCue(card)?.bookmark_matchable !== true)) return;
  if (action === "reject" && guard) {
    noteReviewQueue(review, "action", { action, cardKey: card.key, shotId: card.shotId, release: card.release });
    queueLiveSave(card.shotId, { status: "dismissed" }, "dismiss-queue", false, guard, card.key);
    return;
  }
  if (!["made", "missed"].includes(action) || card.dom.buttons[action].disabled) return;
  const body = { ...liveShotFields(action), time_seconds: card.selected };
  noteReviewQueue(review, "action", { action, outcome: action, cardKey: card.key, shotId: card.shotId, release: card.selected });
  queueLiveSave(card.shotId ?? null, body, guard ? "resolve-release" : "observed", false, guard, card.key);
}

function recordQueueSave(review, pending, updated) {
  if (!pending.queueKey) return;
  const queue = review.queue;
  if (pending.action === "observed" && updated.saved_shot_id) {
    const mark = queue.bookmarks.find((item) => item.key === pending.queueKey);
    if (mark) {
      mark.savedShot = updated.saved_shot_id;
      updateQueueBookmarks(review);
    }
    queue.undo = { action: "undo-observed", shotId: updated.saved_shot_id, guard: { undoCreationKey: pending.key }, key: pending.queueKey };
  } else if (pending.action === "resolve-release" || pending.action === "dismiss-queue") {
    queue.undo = { action: "undo-release", shotId: pending.shotId, guard: { undoBookmarkKey: pending.key }, key: pending.queueKey };
  } else if (pending.action.startsWith("undo-")) {
    const card = queue.cache.get(pending.queueKey);
    const shot = updated.shots.find((item) => item.id === pending.shotId);
    if (card?.shotId && shot?.status === "candidate") {
      card.revision = shot.bookmark_revision;
      const source = queue.order.find((item) => item.key === card.key);
      if (source) source.revision = card.revision;
    }
    queue.undo = null;
  }
}

function inspectionStart(inspection) {
  return inspection.flight ? inspection.flightStart : inspection.start;
}

function renderOutcome(review, target, plan, locked) {
  const inspection = state.outcomeInspection;
  for (const [id, spec] of [["review-outcome", releaseOutcome(review, plan)], ["review-cue-outcome", cueOutcome(target)]]) {
    const button = $(id);
    button.hidden = !spec;
    button.disabled = !spec || locked || Boolean(inspection) || video.readyState < 2 || video.seeking || Boolean(video.error);
  }
  $("outcome-inspection").hidden = !inspection;
  if (!inspection) return;
  const status = $("outcome-review-status");
  const start = inspectionStart(inspection);
  status.dataset.mode = inspection.mode;
  status.dataset.start = start;
  status.dataset.end = inspection.end;
  if (inspection.shotId) {
    status.dataset.shotId = inspection.shotId;
    status.dataset.evidence = inspection.evidence;
  } else {
    delete status.dataset.shotId;
    delete status.dataset.evidence;
  }
  const section = inspection.mode === "release" ? "Marked release" : inspection.flight ? "Full flight" : "Cue outcome";
  const text = section + " · " + clock(start, true) + "–" + clock(inspection.end, true);
  if (status.textContent !== text) status.textContent = text;
  $("outcome-flight").hidden = inspection.mode !== "cue" || inspection.flightStart >= inspection.start;
  $("outcome-flight").setAttribute("aria-pressed", String(inspection.flight));
  $("outcome-rate").setAttribute("aria-pressed", String(video.playbackRate === .5));
  $("outcome-zoom").setAttribute("aria-pressed", String(video.hasAttribute("data-outcome-zoom")));
}

function stripSpec(review, shot = null) {
  const duration = outcomeDuration();
  if (shot) {
    const cue = cueOutcome(shot);
    const release = shot.bookmark_anchor_time;
    if (!cue || !Number.isFinite(release) || release < 0 || release > cue.evidence || cue.evidence - release > 3.8) return null;
    return { ...cue, release };
  }
  if (review.release === null && (!video.paused || !livePositionReady())) return null;
  const release = review.release ?? playheadForInput();
  return { mode: review.release === null ? "playhead" : "bookmark", release, evidence: Math.min(duration, release + 1.05) };
}

function evidenceTimes({ release, evidence }) {
  const duration = Math.floor(outcomeDuration() * 1000) / 1000;
  const flight = release + (evidence - release) * .5;
  const points = [release, flight, evidence - .18, evidence, evidence + .18, evidence + .41, evidence + .69, evidence + 1.18];
  return [...new Set(points.map((point) => Math.min(duration, Math.max(release, point)).toFixed(3)))].sort((a, b) => Number(a) - Number(b));
}

function evidenceLayout(container = stripFrames) {
  const { width, height } = container.getBoundingClientRect();
  return { width: Math.round(width), height: Math.round(height), zoom: stripPanel.hasAttribute("data-zoom") };
}

function noteEvidence(phase, entry, extra = {}) {
  window.dispatchEvent(new CustomEvent("outcome-evidence-strip", { detail: {
    phase, requestId: entry.requestId, mode: entry.mode, release: entry.release, evidence: entry.evidence,
    frameCount: entry.frameCount ?? null, firstFrame: entry.firstFrame ?? null, ...extra
  }}));
}

function noteReleaseEvidence(phase, request, extra = {}) {
  window.dispatchEvent(new CustomEvent("release-evidence-strip", { detail: {
    phase, requestId: request.id, mode: request.entry.mode, release: request.center,
    frameCount: request.frameCount ?? null, firstFrame: request.firstFrame ?? null, ...extra
  }}));
}

function closeEvidenceStrip() {
  if (!state.evidenceStrip) return;
  state.evidenceStrip.controller.abort();
  state.evidenceStrip.releaseRequest?.controller.abort();
  evidenceVisibility.disconnect();
  releaseVisibility.disconnect();
  state.evidenceStrip = null;
  stripPanel.hidden = true;
  delete stripPanel.dataset.state;
  delete stripPanel.dataset.view;
  delete stripPanel.dataset.releaseState;
  delete stripPanel.dataset.releaseRequestId;
  delete stripPanel.dataset.selectedRelease;
  delete stripPanel.dataset.zoom;
  delete stripPanel.dataset.mode;
  delete stripPanel.dataset.release;
  delete stripPanel.dataset.evidence;
  delete stripPanel.dataset.shotId;
  delete stripPanel.dataset.requestId;
  stripPanel.removeAttribute("aria-busy");
  stripFrames.replaceChildren();
  releaseFrames.replaceChildren();
  stripZoom.disabled = true;
  stripZoom.textContent = "Zoom frames";
  stripZoom.setAttribute("aria-pressed", "false");
  $("review-queue-drill-return").hidden = true;
}

function renderEvidenceStrip(review, target, locked) {
  const entry = state.evidenceStrip;
  if (entry && (review !== entry.review || state.draft || (entry.queueCard
    ? !review.queue.open || !review.queue.pageCards.includes(entry.queueCard) || queueCardState(review, entry.queueCard) !== "pending"
    : entry.mode === "cue"
    ? (target && target.id !== entry.shotId) || !inspectedCue(entry)
    : entry.bookmark !== review.release || (entry.mode === "playhead" && entry.bookmark === null &&
      (!video.paused || Math.abs(video.currentTime - entry.release) > .075))))) {
    closeEvidenceStrip();
  }
  const manualSpec = stripSpec(review);
  for (const [id, spec] of [["show-outcome-strip", manualSpec], ["show-release-strip", manualSpec],
    ["show-cue-strip", target && stripSpec(review, target)]]) {
    $(id).hidden = !spec;
    $(id).disabled = !spec || locked || video.readyState < 2 || video.seeking || Boolean(video.error);
  }
}

function evidenceCropVisible(image) {
  const box = image.getBoundingClientRect();
  const height = Math.max(0, Math.min(innerHeight, box.bottom) - Math.max(0, box.top));
  const width = Math.max(0, Math.min(innerWidth, box.right) - Math.max(0, box.left));
  return width > 0 && height > 0 && width * height >= .6 * box.width * box.height;
}

function observeEvidence(container, getState, emit) {
  const observer = new IntersectionObserver((records) => {
    const visible = getState();
    if (!visible || visible.layout || !records.some((r) => r.intersectionRatio >= .6 && container.contains(r.target))) return;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (getState() !== visible || visible.layout || ![...container.querySelectorAll("img")].some(evidenceCropVisible)) return;
      visible.layout = evidenceLayout(container);
      observer.disconnect();
      emit("presented", visible, visible.layout);
    }));
  }, { threshold: .6 });
  new ResizeObserver(() => {
    const visible = getState();
    if (!visible?.layout || container.hidden) return;
    const layout = evidenceLayout(container);
    if (layout.width === visible.layout.width && layout.height === visible.layout.height) return;
    visible.layout = layout;
    emit("resize", visible, layout);
  }).observe(container);
  return observer;
}

const evidenceVisibility = observeEvidence(stripFrames, () => {
  const entry = state.evidenceStrip;
  return entry?.view === "rim" && entry.rimState === "ready" ? entry : null;
}, noteEvidence);
const releaseVisibility = observeEvidence(releaseFrames, () => {
  const entry = state.evidenceStrip;
  return entry?.view === "release" && entry.releaseRequest?.status === "ready" ? entry.releaseRequest : null;
}, noteReleaseEvidence);

function evidenceFigure(frame, label, width, height, request = null) {
  const figure = create("figure", "");
  figure.setAttribute("role", "listitem");
  figure.dataset.time = frame.time_seconds;
  const timestamp = clock(frame.time_seconds, true);
  const image = document.createElement("img");
  image.width = width;
  image.height = height;
  image.alt = (request ? "Full frame at " : "Rim crop at ") + timestamp;
  image.src = "data:image/jpeg;base64," + frame.jpeg_base64;
  const zoom = createButton("outcome-frame-button", "", () => {
    const entry = state.evidenceStrip;
    if (!entry || (request && entry.releaseRequest !== request)) return;
    const container = request ? releaseFrames : stripFrames;
    const wasFocused = figure.hasAttribute("data-focused");
    const previous = container.querySelector("[data-focused]");
    if (previous) {
      previous.removeAttribute("data-focused");
      previous.firstElementChild.setAttribute("aria-pressed", "false");
    }
    if (!wasFocused) figure.setAttribute("data-focused", "");
    zoom.setAttribute("aria-pressed", String(!wasFocused));
    const detail = { ...evidenceLayout(container), frame: frame.time_seconds, zoom: !wasFocused };
    if (request) noteReleaseEvidence("zoom", request, detail);
    else noteEvidence("zoom", entry, detail);
  });
  zoom.setAttribute("aria-label", "Zoom frame at " + timestamp);
  zoom.setAttribute("aria-pressed", "false");
  zoom.append(image);
  const caption = create("figcaption", "", label ? label + " · " + timestamp : timestamp);
  if (request) {
    const select = createButton("button release-frame-select", "Use release", () => selectEvidenceRelease(request, frame.time_seconds));
    select.dataset.releaseSeconds = frame.time_seconds;
    select.setAttribute("aria-label", "Use release at " + frame.time_seconds.toFixed(6) + " seconds");
    select.setAttribute("aria-pressed", "false");
    caption.append(select);
  }
  figure.append(zoom, caption);
  return { figure, image };
}

function renderEvidenceView(entry) {
  const release = entry.view === "release";
  const request = entry.releaseRequest;
  const status = release ? request?.status : entry.rimState;
  stripPanel.dataset.view = entry.view;
  stripPanel.dataset.state = status ?? "idle";
  stripPanel.dataset.releaseState = request?.status ?? "idle";
  stripPanel.setAttribute("aria-busy", String(status === "loading"));
  $("outcome-view-rim").setAttribute("aria-pressed", String(!release));
  $("outcome-view-release").setAttribute("aria-pressed", String(release));
  stripFrames.hidden = release;
  releaseFrames.hidden = !release;
  $("release-strip-controls").hidden = !release;
  stripZoom.disabled = status !== "ready";
  const label = release ? "Release frames" : entry.mode === "cue" ? "Cue frames"
    : entry.mode === "bookmark" ? "Marked release" : "Playhead frames";
  $("outcome-strip-heading").textContent = label + " · " + clock(release ? request?.center ?? entry.release : entry.release, true);
  $("outcome-strip-status").textContent = status === "loading" ? "Loading frames…"
    : status === "error" ? "Frames could not be loaded. Open the view again to retry."
      : release && status === "ready" && entry.selectedRelease != null ? "Release set to " + clock(entry.selectedRelease, true) + "." : "";
  if (release && request) {
    const loading = request.status === "loading";
    $("release-strip-earlier").disabled = loading || request.center <= 0;
    $("release-strip-later").disabled = loading || request.center >= outcomeDuration();
    $("release-strip-neighbors").disabled = loading;
    $("release-strip-neighbors").setAttribute("aria-pressed", String(request.span === 0));
    $("release-strip-neighbors").textContent = request.span === 0 ? "Wider window" : "Adjacent frames";
  }
}

function setEvidenceView(entry, view) {
  entry.view = view;
  renderEvidenceView(entry);
  if (view === "release") {
    const request = entry.releaseRequest;
    if (!request || request.status === "error") loadReleaseFrames(entry, request?.center ?? entry.release, request?.span ?? .8);
    else if (request.status === "ready" && !request.layout) {
      for (const image of releaseFrames.querySelectorAll("img")) releaseVisibility.observe(image);
    }
  } else if (entry.rimState === "idle" || entry.rimState === "error") loadRimFrames(entry);
  else if (entry.rimState === "ready" && !entry.layout) {
    for (const image of stripFrames.querySelectorAll("img")) evidenceVisibility.observe(image);
  }
  if (video.paused) $("outcome-strip-heading").scrollIntoView({ block: "nearest", behavior: "instant" });
}

function openEvidenceStrip(spec, trigger, view = "rim", queueCard = null) {
  if (!spec || !state.liveReview || !state.video || video.readyState < 2 || video.seeking || video.error) return;
  const review = state.liveReview;
  const existing = state.evidenceStrip;
  if (existing && existing.review === review && existing.queueCard === queueCard && existing.release === spec.release &&
      existing.evidence === spec.evidence && existing.shotId === spec.shotId) {
    setEvidenceView(existing, view);
    return;
  }
  closeEvidenceStrip();
  const entry = { ...spec, trigger, review, queueCard, bookmark: review.release, requestId: ++stripRequestId,
    controller: new AbortController(), rimState: "idle" };
  state.evidenceStrip = entry;
  stripPanel.dataset.mode = entry.mode;
  stripPanel.dataset.requestId = entry.requestId;
  stripPanel.dataset.release = entry.release;
  stripPanel.dataset.evidence = entry.evidence;
  if (entry.shotId) stripPanel.dataset.shotId = entry.shotId;
  stripPanel.hidden = false;
  $("review-queue-drill-return").hidden = !queueCard;
  setEvidenceView(entry, view);
}

function validEvidenceFrames(frames, width, height) {
  return Array.isArray(frames) && frames.length > 0 && Number.isInteger(width) && Number.isInteger(height) &&
    width > 0 && height > 0 && frames.every((frame) => Number.isFinite(frame?.time_seconds) &&
      Number.isFinite(frame?.requested_seconds) && typeof frame?.jpeg_base64 === "string");
}

async function loadRimFrames(entry) {
  entry.rimState = "loading";
  renderEvidenceView(entry);
  const [x, y] = state.evidenceRim ?? defaultRim;
  const query = new URLSearchParams({ x, y });
  const timestamps = evidenceTimes(entry);
  for (const time of timestamps) query.append("t", time);
  noteEvidence("request", entry, { requestedFrameCount: timestamps.length });
  try {
    const { frames, width, height } = await api(videoPath(entry.review.videoId) + "/outcome-evidence?" + query, {
      signal: entry.controller.signal
    });
    if (state.evidenceStrip !== entry) return;
    if (!validEvidenceFrames(frames, width, height) || frames.length !== timestamps.length) {
      throw new Error("Unreadable evidence response");
    }
    entry.frameCount = frames.length;
    entry.firstFrame = frames[0].time_seconds;
    noteEvidence("loaded", entry);
    const figures = frames.map((frame, i) => {
      const label = i === 0 ? (entry.mode === "playhead" ? "Playhead" : entry.mode === "cue" ? "Cue release" : "Release")
        : entry.mode === "cue" && Math.abs(frame.requested_seconds - entry.evidence) < .001 ? "Rim estimate" : "";
      return evidenceFigure(frame, label, width, height);
    });
    await Promise.all(figures.map(({ image }) => image.decode()));
    if (state.evidenceStrip !== entry) return;
    stripFrames.replaceChildren(...figures.map(({ figure }) => figure));
    entry.rimState = "ready";
    renderEvidenceView(entry);
    if (entry.view === "rim") {
      if (video.paused) stripPanel.scrollIntoView({ block: "nearest", behavior: "instant" });
      for (const { image } of figures) evidenceVisibility.observe(image);
    }
  } catch {
    if (state.evidenceStrip !== entry) return;
    entry.rimState = "error";
    renderEvidenceView(entry);
    noteEvidence("error", entry, { error: "load" });
  }
}

async function loadReleaseFrames(entry, center, span) {
  entry.releaseRequest?.controller.abort();
  releaseVisibility.disconnect();
  releaseFrames.replaceChildren();
  const request = { entry, center: Math.min(outcomeDuration(), Math.max(0, center)), span,
    id: ++stripRequestId, controller: new AbortController(), status: "loading" };
  entry.releaseRequest = request;
  stripPanel.dataset.releaseRequestId = request.id;
  renderEvidenceView(entry);
  const query = new URLSearchParams({ t: request.center.toFixed(6), span });
  const current = () => state.evidenceStrip === entry && entry.releaseRequest === request;
  noteReleaseEvidence("request", request, { span });
  try {
    const { frames, width, height } = await api(videoPath(entry.review.videoId) + "/release-evidence?" + query,
      { signal: request.controller.signal });
    if (!current()) return;
    if (!validEvidenceFrames(frames, width, height)) throw new Error("Unreadable release evidence");
    request.frameCount = frames.length;
    request.firstFrame = frames[0].time_seconds;
    noteReleaseEvidence("loaded", request);
    const figures = frames.map((frame) => evidenceFigure(frame, "", width, height, request));
    await Promise.all(figures.map(({ image }) => image.decode()));
    if (!current()) return;
    request.times = new Set(frames.map((frame) => frame.time_seconds));
    releaseFrames.replaceChildren(...figures.map(({ figure }) => figure));
    request.status = "ready";
    renderReleaseSelection(entry);
    renderEvidenceView(entry);
    if (entry.view === "release") {
      if (video.paused) $("outcome-strip-heading").scrollIntoView({ block: "nearest", behavior: "instant" });
      for (const { image } of figures) releaseVisibility.observe(image);
    }
  } catch {
    if (!current()) return;
    request.status = "error";
    renderEvidenceView(entry);
    noteReleaseEvidence("error", request, { error: "load" });
  }
}

function renderReleaseSelection(entry) {
  for (const button of releaseFrames.querySelectorAll("[data-release-seconds]")) {
    const selected = Number(button.dataset.releaseSeconds) === entry.selectedRelease;
    button.closest("figure").toggleAttribute("data-selected", selected);
    button.setAttribute("aria-pressed", String(selected));
    button.textContent = selected ? "Selected release" : "Use release";
  }
}

function selectEvidenceRelease(request, time) {
  const { entry } = request;
  const review = state.liveReview;
  if (state.evidenceStrip !== entry || entry.releaseRequest !== request || entry.view !== "release" ||
      review !== entry.review || state.saving || state.busy || state.suggesting || state.draft || review.pending ||
      !request.times?.has(time) || time < 0 || time > outcomeDuration()) return;
  if (entry.queueCard) {
    if (!currentQueueCard(review, entry.queueCard)) return;
    selectQueueFrame(review, entry.queueCard, time);
    entry.selectedRelease = time;
    stripPanel.dataset.selectedRelease = time;
    renderReleaseSelection(entry);
    renderEvidenceView(entry);
    return;
  }
  if (entry.shotId && (currentLiveCue(review)?.id !== entry.shotId || !inspectedCue(entry))) return;
  entry.selectedRelease = time;
  entry.bookmark = time;
  stripPanel.dataset.selectedRelease = time;
  markLiveRelease(review, time, entry.shotId ?? null);
  renderReleaseSelection(entry);
  renderEvidenceView(entry);
  noteReleaseEvidence("selection", request, { selected: time, shotId: entry.shotId ?? null });
}

function cancelOutcomeFrame(inspection) {
  if (inspection.frameRequest === null) return;
  video.cancelVideoFrameCallback(inspection.frameRequest);
  inspection.frameRequest = null;
}

function keepOutcomeBounds(position = video.currentTime) {
  const inspection = state.outcomeInspection;
  if (!inspection || video.paused || video.seeking) return;
  if (position >= inspection.end) {
    video.pause();
    cancelOutcomeFrame(inspection);
    return;
  }
  if (inspection.frameRequest !== null || !video.requestVideoFrameCallback) return;
  inspection.frameRequest = video.requestVideoFrameCallback((_now, frame) => {
    inspection.frameRequest = null;
    if (state.outcomeInspection === inspection) keepOutcomeBounds(frame.mediaTime);
  });
}

function seekOutcome(inspection, seconds) {
  if (Math.abs(video.currentTime - seconds) < .001 && !video.seeking) return;
  inspection.seekTarget = seconds;
  video.currentTime = seconds;
  updatePlayhead();
}

function replayOutcome() {
  const inspection = state.outcomeInspection;
  if (!inspection) return;
  cancelOutcomeFrame(inspection);
  seekOutcome(inspection, inspectionStart(inspection));
  video.play().catch(() => {
    if (state.outcomeInspection === inspection) displayMessage("live-status", "Press play to inspect this window.");
  });
}

function beginOutcome(spec, trigger) {
  if (!spec || state.outcomeInspection || video.seeking || video.readyState < 2 || video.error) return;
  state.outcomeInspection = {
    ...spec, trigger, review: state.liveReview, cursor: video.currentTime, rate: video.playbackRate,
    wasPlaying: !video.paused && !video.ended, flight: false, seekTarget: null, frameRequest: null
  };
  video.playbackRate = 1;
  refreshLiveReview();
  $("outcome-replay").focus({ preventScroll: true });
  replayOutcome();
}

function closeOutcome({ returnToCursor = false, keepPlayback = false, render = true } = {}) {
  const inspection = state.outcomeInspection;
  if (!inspection) return;
  state.outcomeInspection = null;
  cancelOutcomeFrame(inspection);
  delete video.dataset.outcomeZoom;
  video.playbackRate = inspection.rate;
  if (!keepPlayback) video.pause();
  if (returnToCursor && video.readyState >= 1 && !video.error) {
    const cursor = Math.min(outcomeDuration(), inspection.cursor);
    if (Math.abs(video.currentTime - cursor) >= .001 || video.seeking) video.currentTime = cursor;
    if (inspection.wasPlaying && cursor < outcomeDuration()) video.play().catch(() => {});
    updatePlayhead();
  }
  $("outcome-inspection").hidden = true;
  if (render) refreshLiveReview();
}

function stepOutcome(offset) {
  const inspection = state.outcomeInspection;
  if (!inspection) return;
  video.pause();
  cancelOutcomeFrame(inspection);
  const seconds = Math.min(inspection.end, Math.max(inspectionStart(inspection), video.currentTime + offset));
  seekOutcome(inspection, seconds);
}

function refreshLiveReview() {
  const review = state.liveReview;
  $("live-review").hidden = !review;
  if (!review) {
    refreshReviewQueue(null);
    return;
  }
  const inspection = state.outcomeInspection;
  if (inspection && (inspection.review !== review || (inspection.mode === "release"
    ? review.release !== inspection.release : !inspectedCue(inspection)))) {
    closeOutcome({ returnToCursor: true, render: false });
  }
  const blocked = state.busy || state.saving || state.suggesting || Boolean(state.draft);
  const locked = blocked || Boolean(review.pending);
  $("live-review").dataset.mode = review.mode;
  $("live-cue-actions").hidden = review.mode !== "assisted";
  if (review.mode === "assisted") refreshLiveCueSelect(review, locked);
  const target = currentLiveCue(review);
  const targetId = target?.id ?? null;
  const label = $("live-cue-label");
  if (targetId !== review.cueId) {
    review.cueId = targetId;
    review.cueVersion += 1;
    setSelected(targetId);
    if (liveCueActions.some((id) => $(id) === document.activeElement)) label.focus({ preventScroll: true });
  }
  if (target) label.dataset.shotId = target.id;
  else delete label.dataset.shotId;
  const cueLabel = state.outcomeInspection?.shotId ? "Inspecting cue at " : review.pinnedId ? "Pinned cue at " : "Suggestion at ";
  const description = target ? cueLabel + clock(target.time_seconds, true)
    : "No active suggestion";
  if (label.textContent !== description) label.textContent = description;
  const marked = nearbyMarkedRelease(review, target);
  const useBookmark = $("live-use-bookmark");
  $("live-use-bookmark-field").hidden = marked === null;
  useBookmark.disabled = locked || marked === null;
  useBookmark.checked = marked !== null && review.correction?.shotId === target.id && review.correction.release === marked;
  if (marked !== null) {
    const choice = $("live-bookmark-choice");
    const text = "Use marked release " + clock(marked, true);
    if (choice.textContent !== text) choice.textContent = text;
  }
  const markLabel = $("live-mark-label");
  const bookmarked = review.release !== null;
  const markText = bookmarked ? "Release at " + clock(review.release, true)
    : video.ended ? "End of clip" : "Mark at playhead";
  if (markLabel.textContent !== markText) markLabel.textContent = markText;
  if (bookmarked) markLabel.dataset.releaseSeconds = review.release;
  else delete markLabel.dataset.releaseSeconds;

  const plan = currentBookmarkPlan(review);
  const linked = plan?.kind === "link";
  const needsChoice = plan?.kind === "choose";
  const pendingLink = review.pending?.action === "resolve-release" ? review.pending : null;
  const releaseTarget = $("live-release-target");
  if (pendingLink) releaseTarget.dataset.shotId = pendingLink.shotId;
  else if (linked) releaseTarget.dataset.shotId = plan.shotId;
  else delete releaseTarget.dataset.shotId;
  const cueTime = pendingLink?.guard?.expectedCueTime ?? plan?.cueTime;
  const releaseText = pendingLink || linked ? "Update suggestion at " + clock(cueTime, true)
    : needsChoice ? (plan.stale ? "Cue changed. Choose a cue or use manual entry." : "Nearby shots need a choice.")
      : bookmarked && review.mode === "assisted" ? "New manual shot" : "";
  if (releaseTarget.textContent !== releaseText) releaseTarget.textContent = releaseText;
  releaseTarget.hidden = !releaseText;
  $("live-release-manual").hidden = !plan;
  $("live-release-manual").disabled = locked;
  for (const id of liveCueActions) $(id).disabled = locked || !target;
  for (const id of liveTypeFields) $(id).disabled = locked;
  $("live-points-field").hidden = $("live-shot-kind").value === "free_throw";
  $("live-mark-release").disabled = locked || !livePositionReady();
  $("live-clear-release").hidden = !bookmarked;
  $("live-clear-release").disabled = locked;
  for (const outcome of ["made", "missed"]) {
    const mark = $("live-mark-" + outcome);
    mark.disabled = locked || needsChoice || video.seeking ||
      (!bookmarked && (!livePositionReady() || Boolean(state.outcomeInspection)));
    mark.setAttribute("aria-label", linked ? "Mark linked suggestion " + outcome + " at saved release"
      : "Mark " + outcome + (bookmarked ? " at saved release" : " at playhead"));
  }
  const observedTime = observedReleaseTime(review);
  const observed = $("live-observed-label");
  const observedText = observedTime === null ? "Add observed attempt" : "Add observed attempt · " + clock(observedTime, true);
  if (observed.textContent !== observedText) observed.textContent = observedText;
  for (const outcome of ["made", "missed"]) $("live-observed-" + outcome).disabled = locked || observedTime === null;
  const undoObserved = $("live-undo-observed");
  undoObserved.hidden = !review.undoObserved;
  undoObserved.disabled = locked;
  if (review.undoObserved) undoObserved.setAttribute("aria-label", "Undo addition at " + clock(review.undoObserved.release, true));
  $("live-undo").disabled = locked || !review.undoId;
  const undoRelease = $("live-undo-release");
  undoRelease.hidden = !review.undoRelease;
  undoRelease.disabled = locked;
  if (review.undoRelease) {
    undoRelease.setAttribute("aria-label", "Undo cue decision at " + clock(review.undoRelease.release, true));
  }
  $("live-stop").disabled = blocked;
  $("review-queue-open").disabled = blocked;
  $("review-queue-bookmark").disabled = locked || !livePositionReady();
  $("live-retry").hidden = !review.pending || state.saving;
  $("live-retry").disabled = blocked;
  renderOutcome(review, target, plan, locked);
  renderEvidenceStrip(review, target, blocked);
  refreshReviewQueue(review);
}

function liveShotFields(outcome) {
  const kind = $("live-shot-kind").value;
  const points = $("live-shot-points").value;
  return {
    kind, outcome, status: "confirmed",
    points: kind === "field_goal" && points ? Number(points) : null,
    tag: $("live-shot-tag").value || null
  };
}

function observedReleaseTime(review) {
  if (!review || state.outcomeInspection) return null;
  if (review.release !== null) return review.release;
  return video.paused && livePositionReady() ? playheadForInput() : null;
}

function queueLiveSave(shotId, body, action, useBookmark = false, guard = null, queueKey = null) {
  const review = state.liveReview;
  if (!review || review.pending || state.saving || state.busy || state.suggesting || state.draft) return;
  review.pending = {
    shotId, body, action, guard, queueKey, key: shotId && !guard ? null : crypto.randomUUID(),
    bookmarked: useBookmark || (action === "mark" && review.release !== null)
  };
  setStored("sessionStorage", livePendingKey(review.videoId), JSON.stringify({
    mode: review.mode, pending: review.pending
  }));
  saveLiveReview();
}

async function saveLiveReview() {
  const review = state.liveReview;
  const pending = review?.pending;
  if (!pending || state.saving || state.busy || state.suggesting || state.draft) return;
  state.saving = true;
  displayMessage("live-status", "Saving…");
  if (pending.queueKey) showQueueStatus("Saving…");
  refreshControls();
  try {
    const updated = await writeShot(review.videoId, pending.shotId, pending.body, pending.key, pending.guard);
    review.pending = null;
    setStored("sessionStorage", livePendingKey(review.videoId), null);
    if (state.liveReview !== review || state.video.id !== review.videoId) return;
    if (pending.action === "dismiss") review.undoId = pending.shotId;
    if (pending.action === "undo") review.undoId = null;
    if (pending.action === "resolve-release") {
      review.undoRelease = { shotId: pending.shotId, key: pending.key, release: pending.body.time_seconds };
    }
    if (pending.action === "undo-release") review.undoRelease = null;
    if (!pending.shotId && updated.saved_shot_id && ["mark", "observed"].includes(pending.action)) {
      const saved = updated.shots.find((shot) => shot.id === updated.saved_shot_id && shot.status === "confirmed");
      if (saved) setObservedUndo(review, { shotId: saved.id, key: pending.key, release: saved.time_seconds });
    }
    if (pending.action === "undo-observed") setObservedUndo(review, null);
    if (pending.bookmarked) {
      review.release = null;
      review.correction = null;
      setBookmarkPlan(review);
      const entry = state.evidenceStrip;
      if (entry) {
        entry.selectedRelease = null;
        delete stripPanel.dataset.selectedRelease;
        renderReleaseSelection(entry);
        renderEvidenceView(entry);
      }
    }
    recordQueueSave(review, pending, updated);
    present(updated);
    const message = ["dismiss", "dismiss-queue"].includes(pending.action) ? "Suggestion dismissed."
      : pending.action === "undo" || pending.action === "undo-release" ? "Suggestion restored."
        : pending.action === "undo-observed" ? "Observed attempt removed." : "Shot saved.";
    displayMessage("live-status", message);
    if (pending.queueKey) {
      showQueueStatus(message);
      noteReviewQueue(review, "commit", { cardKey: pending.queueKey, shotId: pending.shotId ?? updated.saved_shot_id,
        action: pending.action, outcome: pending.body.outcome, release: pending.body.time_seconds });
    }
  } catch (error) {
    const rejected = error instanceof RequestError && error.status >= 400 && error.status < 500 && error.status !== 408;
    if (rejected) {
      review.pending = null;
      setStored("sessionStorage", livePendingKey(review.videoId), null);
      if (["resolve-release", "dismiss-queue"].includes(pending.action) && error.status === 409) {
        if (!pending.queueKey) setBookmarkPlan(review, { kind: "choose", stale: true });
        if (state.liveReview === review) {
          try {
            const updated = await api(videoPath(review.videoId));
            if (state.liveReview === review) present(updated);
          } catch {
            // The guarded save already failed. The reviewer can still choose a manual entry.
          }
        }
      }
      if (pending.action === "undo-release" && error.status === 409) review.undoRelease = null;
      if (pending.action === "undo-observed" && [404, 409].includes(error.status)) setObservedUndo(review, null);
      if (pending.queueKey && pending.action.startsWith("undo-") && [404, 409].includes(error.status)) review.queue.undo = null;
    }
    if (state.liveReview === review) {
      const message = rejected ? error.message : "Save interrupted. Retry the same decision.";
      displayMessage("live-status", message);
      if (pending.queueKey) showQueueStatus(message);
    }
  } finally {
    state.saving = false;
    refreshControls();
  }
}

function bindLiveCueAction(id, outcome) {
  const button = $(id);
  let pointerTarget;
  let focusTarget;
  const displayed = () => {
    const review = state.liveReview;
    return { review, cueId: review?.cueId, version: review?.cueVersion };
  };
  button.addEventListener("focus", () => { focusTarget = displayed(); });
  button.addEventListener("pointerdown", () => { pointerTarget = displayed(); });
  button.addEventListener("pointercancel", () => { pointerTarget = null; });
  button.addEventListener("click", (event) => {
    const expected = event.detail ? pointerTarget : focusTarget;
    pointerTarget = null;
    const review = state.liveReview;
    if (event.detail > 1 || !expected || !review || expected.review !== review ||
        expected.version !== review.cueVersion || expected.cueId !== review.cueId) return;
    const target = currentLiveCue(review);
    if (!target || target.id !== expected.cueId) {
      refreshLiveReview();
      return;
    }
    const body = outcome ? liveShotFields(outcome) : { status: "dismissed" };
    const marked = nearbyMarkedRelease(review, target);
    const correctRelease = Boolean(outcome && marked !== null && review.correction?.shotId === target.id &&
      review.correction.release === marked);
    if (correctRelease) body.time_seconds = marked;
    queueLiveSave(target.id, body, outcome ? "confirm" : "dismiss", correctRelease);
  });
}

function bindReleaseAction(button, snapshot, activate) {
  let pointerIntent;
  let focusIntent;
  button.addEventListener("focus", () => { focusIntent = snapshot(); });
  button.addEventListener("pointerdown", () => { pointerIntent = snapshot(); });
  button.addEventListener("pointercancel", () => { pointerIntent = null; });
  button.addEventListener("click", (event) => {
    const expected = event.detail ? pointerIntent : focusIntent;
    pointerIntent = null;
    if (event.detail <= 1 && !button.disabled && expected) activate(expected);
  });
}

function bindBookmarkOutcome(outcome) {
  const snapshot = () => ({ review: state.liveReview, revision: state.liveReview?.bookmarkRevision });
  bindReleaseAction($("live-mark-" + outcome), snapshot, (expected) => {
    const review = state.liveReview;
    if (!review || expected.review !== review ||
        expected.revision !== review.bookmarkRevision) return;
    const plan = currentBookmarkPlan(review);
    if (plan?.kind === "choose") {
      refreshLiveReview();
      return;
    }
    const body = { ...liveShotFields(outcome), time_seconds: review.release ?? playheadForInput() };
    if (plan?.kind === "link") {
      queueLiveSave(plan.shotId, body, "resolve-release", true, {
        expectedCueTime: plan.cueTime, expectedCueRevision: plan.cueRevision
      });
      return;
    }
    queueLiveSave(null, body, "mark");
  });
}

function bindObservedOutcome(outcome) {
  const snapshot = () => {
    const review = state.liveReview;
    return { review, revision: review?.bookmarkRevision, time: observedReleaseTime(review) };
  };
  bindReleaseAction($("live-observed-" + outcome), snapshot, (expected) => {
    const current = snapshot();
    if (!current.review || current.time === null || current.review !== expected.review ||
        current.revision !== expected.revision || current.time !== expected.time) return;
    queueLiveSave(null, { ...liveShotFields(outcome), time_seconds: current.time }, "observed", current.review.release !== null);
  });
}

function seek(seconds) {
  closeOutcome({ render: false });
  stopCuePlayback();
  video.pause();
  state.seekTime = seconds;
  if (video.readyState >= 1) {
    video.currentTime = seconds;
    state.seekTime = null;
  }
  updatePlayhead();
  if (state.liveReview) refreshLiveReview();
}

function selectFilter(value, moveFocus = false) {
  state.filter = value;
  renderShots();
  if (moveFocus) {
    $("shots-heading").scrollIntoView({ block: "nearest", behavior: "instant" });
    $("shot-filter").focus({ preventScroll: true });
  }
}

function playheadForInput() {
  const seconds = state.seekTime ?? video.currentTime;
  return Math.min(clipDuration(), Math.round(seconds * 1000) / 1000);
}

function makeDraft(shot) {
  return { shot, idempotencyKey: shot ? null : crypto.randomUUID(), pending: null };
}

function openEditor(shot = null, restoredAttempt = null, cueReview = false) {
  if (state.saving || state.busy || state.liveReview?.pending || (!restoredAttempt && state.draft?.pending)) {
    if (state.draft?.pending) $("save-shot").focus();
    return;
  }
  leaveLiveReview();
  const draft = restoredAttempt ?? makeDraft(shot);
  state.cueReview = cueReview;
  if (!restoredAttempt) {
    if (shot && cueReview) setSelected(shot.id);
    else if (shot) selectShot(shot);
    else {
      video.pause();
      setSelected(null);
    }
  }
  state.draft = draft;
  const fields = draft.pending ? { ...shot, ...draft.pending.body } : shot;
  $("editor-heading").textContent = shot ? "Edit shot" : "Add shot";
  $("editor-meta").textContent = shot ? statusLabels[shot.status] + " · " + sourceLabels[shot.source] : "At the current playhead";
  const at = fields?.time_seconds ?? playheadForInput();
  timeInput.max = String(clipDuration());
  timeInput.value = String(at);
  $("shot-kind").value = fields?.kind ?? "field_goal";
  $("shot-outcome").value = fields?.outcome ?? "unknown";
  $("shot-points").value = fields?.points ?? "";
  $("shot-tag").value = fields?.tag ?? "";
  editor.hidden = false;
  refreshEditor();
  displayMessage("editor-error", restoredAttempt ? "The last save was interrupted. Retry to finish saving the same shot." : "");
  (restoredAttempt ? $("save-shot") : timeInput).focus({ preventScroll: cueReview });
  refreshControls();
  if (cueReview) playCue();
}

function refreshEditor() {
  const draft = state.draft;
  if (!draft) return;
  const pending = draft.pending !== null;
  const editing = draft.shot !== null;
  $("editor-cue-row").hidden = !state.cueReview;
  $("replay-cue").disabled = state.saving || pending;
  if (state.cueReview) {
    const count = state.shots.filter((shot) => shot.source === "model" && shot.status === "candidate").length;
    $("cue-review-count").textContent = count + (count === 1 ? " suggestion left" : " suggestions left");
  }
  for (const id of fieldNames) $(id).disabled = state.saving || pending;
  const freeThrow = $("shot-kind").value === "free_throw";
  $("points-field").hidden = freeThrow;
  if (freeThrow) $("shot-points").value = "";
  $("close-editor").disabled = state.saving || pending;
  $("save-shot").disabled = state.saving;
  $("confirm-shot").hidden = pending || !editing || draft.shot.status === "confirmed";
  $("confirm-shot").disabled = state.saving;
  $("dismiss-shot").hidden = pending || !editing || draft.shot.status === "dismissed";
  $("dismiss-shot").disabled = state.saving;
  $("restore-suggestion").hidden = pending || draft.shot?.source !== "model" || draft.shot.status !== "dismissed";
  $("restore-suggestion").disabled = state.saving;
  $("save-shot").textContent = state.saving ? "Saving…" : pending ? "Retry save" : editing ? "Save changes" : "Save shot";
}

function recoverPendingDraft() {
  const stored = getStored("sessionStorage", pendingKey(state.video.id));
  if (!stored) return;
  let draft;
  try {
    draft = JSON.parse(stored);
  } catch {
    return;
  }
  if (!draft?.pending?.body) return;
  const wasBusy = state.busy;
  state.busy = false;
  openEditor(draft.shot, draft);
  state.busy = wasBusy;
}

function closeEditor(moveFocus = true) {
  const previous = state.draft?.shot;
  stopCuePlayback();
  state.cueReview = false;
  state.draft = null;
  editor.hidden = true;
  refreshControls();
  if (moveFocus && previous) {
    const row = [...$("shot-rows").children].find((child) => child.dataset.shotId === String(previous.id));
    const button = row?.querySelector(".shot-edit button");
    if (button) {
      button.focus({ preventScroll: true });
      return;
    }
  }
  if (moveFocus) $("add-shot").focus({ preventScroll: true });
}

function readEditor(status) {
  const fields = new FormData(form);
  const outcome = fields.get("outcome");
  const points = fields.get("points");
  return {
    time_seconds: Number(fields.get("time_seconds")),
    kind: fields.get("kind"),
    outcome,
    points: points ? Number(points) : null,
    tag: fields.get("tag") || null,
    status
  };
}

async function saveDraft(status) {
  if (state.saving || state.busy || !state.draft) return;
  const draft = state.draft;
  const restore = status === "candidate";
  if (!draft.pending && !restore && !form.reportValidity()) return;
  const videoId = state.video.id;
  const pending = draft.pending ?? {
    body: restore ? { status } : readEditor(status ?? draft.shot?.status ?? "confirmed")
  };
  draft.pending = pending;
  setStored("sessionStorage", pendingKey(videoId), JSON.stringify(draft));
  state.saving = true;
  refreshControls();
  refreshEditor();
  displayMessage("editor-error");
  try {
    const updated = await writeShot(videoId, draft.shot?.id, pending.body, draft.idempotencyKey);
    setStored("sessionStorage", pendingKey(videoId), null);
    const advance = state.cueReview && (pending.body.status === "confirmed" || pending.body.status === "dismissed");
    present(updated);
    state.saving = false;
    const next = advance ? nextModelCue() : null;
    if (next) {
      closeEditor(false);
      openEditor(next, null, true);
    } else closeEditor();
    if (advance && !next) {
      displayMessage("notice", "All model suggestions reviewed. Check the full video for any missed attempts.");
      return;
    }
    displayMessage("notice", pending.body.status === "dismissed" ? "Shot dismissed."
      : pending.body.status === "candidate" && draft.shot?.status === "dismissed" ? "Suggestion restored for review."
      : pending.body.status === "confirmed" && draft.shot?.status !== "confirmed" && draft.shot ? "Shot confirmed."
      : "Shot saved.");
  } catch (error) {
    state.saving = false;
    if (error instanceof RequestError && error.status >= 400 && error.status < 500 && error.status !== 408) {
      draft.pending = null;
      setStored("sessionStorage", pendingKey(videoId), null);
    }
    refreshControls();
    refreshEditor();
    displayMessage("editor-error", error.message || "The shot could not be saved.");
    $("save-shot").focus();
  }
}

function validRim(rim) {
  return Array.isArray(rim) && rim.length === 2 && rim.every((value) => Number.isFinite(value) && value >= 0 && value <= 1);
}

function storedRim(videoId) {
  try {
    const rim = JSON.parse(getStored("sessionStorage", rimKey(videoId)));
    if (validRim(rim)) return rim;
  } catch {
    // A malformed saved point can be marked again on the frame.
  }
  return null;
}

function setEvidenceRim(rim) {
  const current = state.evidenceRim ?? defaultRim;
  if (current.some((value, i) => value !== rim[i])) {
    closeEvidenceStrip();
    const review = state.liveReview;
    if (review) {
      review.queue.cache.clear();
      if (review.queue.open) showReviewQueuePage(review, review.queue.page);
    }
  }
  state.evidenceRim = rim;
  setStored("sessionStorage", rimKey(state.video.id), JSON.stringify(rim));
}

function showEvidenceRimForm(show) {
  const toggle = $("outcome-strip-rim-set");
  toggle.setAttribute("aria-expanded", String(show));
  stripRimForm.hidden = !show;
  toggleEvidenceRimTarget(false);
  $("outcome-strip-rim-status").textContent = "";
  if (show) {
    const [x, y] = state.evidenceRim ?? defaultRim;
    $("outcome-strip-rim-x").value = x;
    $("outcome-strip-rim-y").value = y;
  }
}

function toggleEvidenceRimTarget(show) {
  $("outcome-strip-rim-target").hidden = !show;
  $("outcome-strip-rim-pick").setAttribute("aria-pressed", String(show));
}

function pickEvidenceRim(event) {
  const { left, top, width, height } = video.getBoundingClientRect();
  const scale = Math.min(width / video.videoWidth, height / video.videoHeight);
  if (!Number.isFinite(scale) || scale <= 0) return;
  const frameWidth = scale * video.videoWidth;
  const frameHeight = scale * video.videoHeight;
  const x = (event.clientX - left - (width - frameWidth) / 2) / frameWidth;
  const y = (event.clientY - top - (height - frameHeight) / 2) / frameHeight;
  if (!validRim([x, y])) return;
  $("outcome-strip-rim-x").value = x.toFixed(4);
  $("outcome-strip-rim-y").value = y.toFixed(4);
  toggleEvidenceRimTarget(false);
  $("outcome-strip-rim-apply").focus();
  $("outcome-strip-rim-status").textContent = "Apply to use this point for frames and suggestions.";
}

function readRim() {
  const rim = [rimX.valueAsNumber, rimY.valueAsNumber];
  return validRim(rim) ? rim : null;
}

function refreshAssist() {
  const rim = readRim();
  const pending = state.suggesting;
  const frameVisible = rimPreview.readyState >= 2 && !rimPreview.seeking && !state.rimVideoFailed;
  $("rim-target").classList.toggle("is-disabled", !frameVisible || pending);
  $("rim-loading").hidden = frameVisible;
  $("rim-loading").textContent = state.rimVideoFailed ? "Frame unavailable. You can enter the rim coordinates below." : "Loading frame…";
  const marker = $("rim-marker");
  marker.hidden = !frameVisible || !rim;
  if (rim) {
    marker.style.left = 100 * rim[0] + "%";
    marker.style.top = 100 * rim[1] + "%";
  }
  rimFrame.disabled = pending || state.rimVideoFailed || rimPreview.readyState < 1;
  rimX.disabled = pending;
  rimY.disabled = pending;
  $("run-suggestions").disabled = pending || !rim;
  $("run-suggestions").textContent = pending ? "Finding suggestions…" : "Find suggestions";
  $("keep-manual").disabled = pending;
  $("close-suggestions").disabled = pending;
  assistForm.setAttribute("aria-busy", String(pending));
}

function openAssist() {
  if (!state.video || state.busy || state.saving || state.draft || assistDialog.open) return;
  video.pause();
  state.rimInitialTime = state.seekTime ?? video.currentTime;
  state.rimVideoFailed = false;
  rimX.value = "";
  rimY.value = "";
  if (state.evidenceRim) [rimX.value, rimY.value] = state.evidenceRim;
  $("rim-map").style.removeProperty("--rim-aspect");
  rimFrame.value = "0";
  $("rim-frame-time").textContent = clock(state.rimInitialTime, true);
  displayMessage("suggestion-progress");
  displayMessage("suggestion-error");
  assistDialog.showModal();
  rimPreview.src = state.video.url;
  refreshAssist();
}

function seekRimFrame(value) {
  const at = Math.max(0, Math.min(value, Number(rimFrame.max)));
  rimFrame.value = String(at);
  $("rim-frame-time").textContent = clock(at, true);
  if (rimPreview.readyState >= 1) rimPreview.currentTime = at;
}

function selectRimPoint(event) {
  if (state.suggesting || rimPreview.readyState < 2 || rimPreview.seeking || state.rimVideoFailed) return;
  const rect = $("rim-target").getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const normalize = (offset, size) => Math.min(1, Math.max(0, offset / size)).toFixed(4);
  rimX.value = normalize(event.clientX - rect.left, rect.width);
  rimY.value = normalize(event.clientY - rect.top, rect.height);
  refreshAssist();
}

async function findSuggestions(event) {
  event.preventDefault();
  const rim = readRim();
  if (!rim || !state.video || state.suggesting) return;
  const videoId = state.video.id;
  state.suggesting = true;
  setEvidenceRim(rim);
  displayMessage("suggestion-error");
  displayMessage("suggestion-progress", "Scanning the video on this computer.");
  refreshControls();
  refreshAssist();
  let result;
  try {
    const update = await api(videoPath(videoId) + "/suggestions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rim })
    });
    result = update.suggestions;
    if (!Number.isInteger(result?.added) || !Number.isInteger(result?.proposed)) {
      throw new Error("The server did not return suggestion counts.");
    }
    present(update);
  } catch (error) {
    displayMessage("suggestion-error", (error.message || "The scan could not finish.") + " You can retry or continue manually.");
  } finally {
    state.suggesting = false;
    displayMessage("suggestion-progress");
    refreshControls();
    refreshAssist();
  }
  if (!result || $("suggestion-error").textContent) {
    $("run-suggestions").focus();
    return;
  }
  assistDialog.close();
  const seconds = result.elapsed_seconds;
  const time = Number.isFinite(seconds) && seconds >= 0 ? " Scan time " + seconds.toFixed(1) + " s." : "";
  if (result.added > 0) {
    const count = result.added === 1 ? "1 new suggestion is" : result.added + " new suggestions are";
    displayMessage("notice", count + " ready for review." + time);
    selectFilter("candidate", true);
  } else {
    displayMessage("notice", (result.proposed ? "No new suggestions. The matching shots are already recorded." : "No shot suggestions found. You can keep marking shots manually.") + time);
  }
}

async function loadVideo(id) {
  setBusy(true);
  displayMessage("error");
  displayMessage("notice");
  try {
    present(await api(videoPath(id)));
  } catch (error) {
    refreshVideoSelect();
    displayMessage("error", error.message || "The video could not be opened.");
  } finally {
    setBusy(false);
  }
}

async function bootstrap() {
  setBusy(true);
  try {
    const result = await api("/api/videos");
    state.videos = result.videos;
    refreshVideoSelect();
    const previous = getStored("localStorage", videoKey);
    const first = state.videos.find((item) => String(item.id) === previous) ?? state.videos.find((item) => item.is_fixture) ?? state.videos[0];
    if (first) {
      await loadVideo(first.id);
      return;
    }
  } catch (error) {
    displayMessage("error", "The local server could not list videos. Reload to retry.");
  } finally {
    setBusy(false);
  }
}

$("open-suggestions").addEventListener("click", openAssist);
assistForm.addEventListener("submit", findSuggestions);
$("close-suggestions").addEventListener("click", () => assistDialog.close());
$("keep-manual").addEventListener("click", () => assistDialog.close());
assistDialog.addEventListener("cancel", (event) => {
  if (state.suggesting) event.preventDefault();
});
assistDialog.addEventListener("close", () => {
  rimPreview.removeAttribute("src");
  rimPreview.load();
});
rimPreview.addEventListener("loadedmetadata", () => {
  if (!assistDialog.open || !rimPreview.videoHeight) return;
  $("rim-map").style.setProperty("--rim-aspect", String(rimPreview.videoWidth / rimPreview.videoHeight));
  const duration = Number.isFinite(rimPreview.duration) ? rimPreview.duration : clipDuration();
  rimFrame.max = String(Math.max(0, duration - .035));
  seekRimFrame(state.rimInitialTime);
  refreshAssist();
});
for (const event of ["loadeddata", "seeked", "seeking"]) {
  rimPreview.addEventListener(event, () => {
    if (assistDialog.open) refreshAssist();
  });
}
rimPreview.addEventListener("error", () => {
  if (!assistDialog.open) return;
  state.rimVideoFailed = true;
  refreshAssist();
});
rimFrame.addEventListener("input", () => seekRimFrame(rimFrame.valueAsNumber));
rimX.addEventListener("input", refreshAssist);
rimY.addEventListener("input", refreshAssist);
$("rim-target").addEventListener("click", selectRimPoint);
$("outcome-strip-rim-set").addEventListener("click", () => showEvidenceRimForm(stripRimForm.hidden));
$("outcome-strip-rim-pick").addEventListener("click", () => {
  if (video.readyState < 1 || video.error || video.hasAttribute("data-outcome-zoom")) {
    $("outcome-strip-rim-status").textContent = "Show the full video frame first or enter the coordinates.";
    return;
  }
  const show = $("outcome-strip-rim-target").hidden;
  toggleEvidenceRimTarget(show);
  $("outcome-strip-rim-status").textContent = show ? "Select the center of the rim on the video." : "";
  if (show) video.scrollIntoView({ block: "nearest", behavior: "instant" });
});
$("outcome-strip-rim-target").addEventListener("click", pickEvidenceRim);
stripRimForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const rim = [$("outcome-strip-rim-x").valueAsNumber, $("outcome-strip-rim-y").valueAsNumber];
  if (!state.video || !validRim(rim)) return;
  setEvidenceRim(rim);
  showEvidenceRimForm(false);
  $("outcome-strip-rim-set").focus({ preventScroll: true });
});

upload.addEventListener("click", () => $("video-file").click());
$("video-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  setBusy(true);
  displayMessage("error");
  displayMessage("notice", "Preparing " + file.name + " for playback…");
  const body = new FormData();
  body.append("file", file);
  try {
    present(await api("/api/videos", { method: "POST", body }));
    displayMessage("notice", "Video ready to review.");
  } catch (error) {
    displayMessage("notice");
    displayMessage("error", error.message || "The video could not be uploaded.");
  } finally {
    setBusy(false);
  }
});
videoSelect.addEventListener("change", () => loadVideo(videoSelect.value));
video.addEventListener("error", () => {
  closeEvidenceStrip();
  closeOutcome({ render: false });
  refreshLiveReview();
  if (video.getAttribute("src")) displayMessage("error", "The browser could not load this footage. Try reloading the video or uploading it again.");
});
video.addEventListener("loadedmetadata", () => {
  const bounds = state.cuePlayback;
  if (state.seekTime !== null) seek(state.seekTime);
  else updatePlayhead();
  if (bounds) {
    state.cuePlayback = bounds;
    startCuePlayback();
  }
});
video.addEventListener("timeupdate", () => {
  updatePlayhead();
  if (state.cuePlayback && video.currentTime >= state.cuePlayback.end) stopCuePlayback();
  keepOutcomeBounds();
  if (state.liveReview) refreshLiveReview();
});
video.addEventListener("seeking", () => {
  const inspection = state.outcomeInspection;
  if (inspection && (inspection.seekTarget === null || Math.abs(inspection.seekTarget - video.currentTime) > .04)) {
    closeOutcome({ keepPlayback: true, render: false });
  }
  const bounds = state.cuePlayback;
  if (bounds && (video.currentTime < bounds.start - .05 || video.currentTime > bounds.end + .05)) {
    state.cuePlayback = null;
  }
  if (state.liveReview) refreshLiveReview();
});
video.addEventListener("ended", () => {
  stopCuePlayback();
  if (state.outcomeInspection) cancelOutcomeFrame(state.outcomeInspection);
  if (state.liveReview) refreshLiveReview();
});
video.addEventListener("seeked", () => {
  if (state.outcomeInspection) state.outcomeInspection.seekTarget = null;
  keepOutcomeBounds();
  refreshLiveReview();
});
video.addEventListener("play", () => {
  keepOutcomeBounds();
  if (state.liveReview) refreshLiveReview();
});
video.addEventListener("pause", () => {
  if (state.outcomeInspection) cancelOutcomeFrame(state.outcomeInspection);
  if (state.liveReview) refreshLiveReview();
});
video.addEventListener("ratechange", () => {
  if (state.outcomeInspection) refreshLiveReview();
});
video.addEventListener("loadeddata", refreshLiveReview);
$("timeline-track").addEventListener("click", (event) => {
  if (event.target.closest("button")) return;
  const rect = $("timeline-track").getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  seek(ratio * clipDuration());
});
$("shot-filter").addEventListener("change", () => selectFilter($("shot-filter").value));
$("counted-shots").addEventListener("click", () => selectFilter("counted", true));
for (const button of $("splits").querySelectorAll("button")) {
  button.addEventListener("click", () => selectFilter(button.dataset.filter, true));
}
$("review-suggestions").addEventListener("click", startCueReview);
$("review-full-clip").addEventListener("click", () => beginLiveReview("assisted"));
$("start-manual-review").addEventListener("click", () => beginLiveReview("manual"));
$("live-stop").addEventListener("click", () => {
  const entry = state.liveReview?.mode === "assisted" && nextModelCue() ? "review-full-clip" : "start-manual-review";
  closeOutcome({ returnToCursor: true, render: false });
  leaveLiveReview();
  $(entry).focus({ preventScroll: true });
});
$("live-shot-kind").addEventListener("change", refreshLiveReview);
$("review-queue-open").addEventListener("click", openReviewQueue);
$("review-queue-close").addEventListener("click", () => {
  closeReviewQueue(state.liveReview);
  $("review-queue-open").focus();
});
$("review-queue-change-kind").addEventListener("click", () => $("live-shot-kind").focus());
$("review-queue-bookmark").addEventListener("click", () => {
  if (livePositionReady()) addQueueBookmark(state.liveReview, playheadForInput());
});
$("review-queue-add-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("review-queue-time");
  addQueueBookmark(state.liveReview, input.valueAsNumber);
  input.value = "";
});
$("review-queue-add-marked").addEventListener("click", () => addQueueBookmark(state.liveReview, state.liveReview?.release));
$("review-queue-load").addEventListener("click", loadReviewQueue);
$("review-queue-cancel").addEventListener("click", () => {
  const review = state.liveReview;
  if (!review?.queue.open) return;
  stopQueueLoad(review);
  showQueueStatus("Loading canceled.");
  refreshReviewQueue(review);
});
for (const [id, offset] of [["review-queue-prev", -1], ["review-queue-next", 1]]) {
  $(id).addEventListener("click", () => {
    const review = state.liveReview;
    if (!review?.queue.open) return;
    showReviewQueuePage(review, review.queue.page + offset);
    noteReviewQueue(review, "page", { page: review.queue.page, cardCount: review.queue.pageCards.length });
  });
}
$("review-queue-drill-return").addEventListener("click", () => {
  closeEvidenceStrip();
  openReviewQueue();
});
$("review-queue-undo").addEventListener("click", () => {
  const review = state.liveReview;
  const receipt = review?.queue.undo;
  if (!receipt || !queueControlsReady(review)) return;
  queueLiveSave(receipt.shotId, {}, receipt.action, false, receipt.guard, receipt.key);
});
$("review-queue-retry-save").addEventListener("click", saveLiveReview);
$("live-retry").addEventListener("click", saveLiveReview);
$("live-cue-select").addEventListener("change", (event) => {
  const review = state.liveReview;
  if (review?.mode !== "assisted" || event.target.disabled) return;
  const picked = state.shots.find((shot) => shot.id === event.target.value && isPendingModelCue(shot));
  if (state.evidenceStrip?.mode === "cue" && state.evidenceStrip.shotId !== picked?.id) closeEvidenceStrip();
  closeOutcome({ returnToCursor: true, render: false });
  setLivePin(review, picked?.id ?? null);
  event.target.value = review.pinnedId ?? "";
  refreshLiveReview();
});
$("live-use-bookmark").addEventListener("change", (event) => {
  const review = state.liveReview;
  if (review?.mode !== "assisted" || event.target.disabled) return;
  const cue = currentLiveCue(review);
  const marked = nearbyMarkedRelease(review, cue);
  review.correction = event.target.checked && marked !== null ? { shotId: cue.id, release: marked } : null;
  review.cueVersion += 1;
  refreshLiveReview();
});
$("live-undo").addEventListener("click", (event) => {
  const shot = state.shots.find((item) => item.id === state.liveReview?.undoId && item.status === "dismissed");
  if (event.detail <= 1 && shot) queueLiveSave(shot.id, { status: "candidate" }, "undo");
});
bindReleaseAction($("live-undo-release"),
  () => ({ review: state.liveReview, receipt: state.liveReview?.undoRelease }),
  ({ review, receipt }) => {
    if (receipt && review === state.liveReview && receipt === review.undoRelease) {
      queueLiveSave(receipt.shotId, {}, "undo-release", false, { undoBookmarkKey: receipt.key });
    }
  });
bindReleaseAction($("live-undo-observed"),
  () => ({ review: state.liveReview, receipt: state.liveReview?.undoObserved }),
  ({ review, receipt }) => {
    if (receipt && review === state.liveReview && receipt === review.undoObserved) {
      queueLiveSave(receipt.shotId, {}, "undo-observed", false, { undoCreationKey: receipt.key });
    }
  });
bindLiveCueAction("live-made", "made");
bindLiveCueAction("live-missed", "missed");
bindLiveCueAction("live-dismiss");
$("live-mark-release").addEventListener("click", (event) => {
  if (event.detail > 1 || $("live-mark-release").disabled || !state.liveReview || !livePositionReady()) return;
  const time = playheadForInput();
  const entry = state.evidenceStrip;
  if (entry?.mode === "playhead" && entry.release === time) entry.bookmark = entry.release;
  markLiveRelease(state.liveReview, time);
});
$("live-release-manual").addEventListener("click", () => {
  const review = state.liveReview;
  if (!review || !review.bookmarkPlan || $("live-release-manual").disabled) return;
  setBookmarkPlan(review);
  refreshLiveReview();
  if (!$("live-mark-made").disabled) $("live-mark-made").focus({ preventScroll: true });
});
$("live-clear-release").addEventListener("click", () => {
  if (!state.liveReview || $("live-clear-release").disabled) return;
  state.liveReview.release = null;
  state.liveReview.correction = null;
  state.liveReview.cueVersion += 1;
  setBookmarkPlan(state.liveReview);
  refreshLiveReview();
  if (!$("live-mark-release").disabled) $("live-mark-release").focus({ preventScroll: true });
});
bindBookmarkOutcome("made");
bindBookmarkOutcome("missed");
bindObservedOutcome("made");
bindObservedOutcome("missed");
for (const [trigger, view] of [["show-outcome-strip", "rim"], ["show-release-strip", "release"]]) {
  bindReleaseAction($(trigger), () => ({
    review: state.liveReview, release: state.liveReview?.release, position: playheadForInput()
  }), ({ review, release, position }) => {
    if (!review || review !== state.liveReview || release !== review.release ||
        (release === null && position !== playheadForInput())) return;
    openEvidenceStrip(stripSpec(review), trigger, view);
  });
}
bindReleaseAction($("show-cue-strip"), () => ({
  review: state.liveReview, shotId: state.liveReview?.cueId, version: state.liveReview?.cueVersion
}), ({ review, shotId, version }) => {
  if (!review || review !== state.liveReview || version !== review.cueVersion) return;
  const shot = currentLiveCue(review);
  if (shot && shot.id === shotId) openEvidenceStrip(stripSpec(review, shot), "show-cue-strip");
});
for (const view of ["rim", "release"]) {
  $("outcome-view-" + view).addEventListener("click", () => {
    if (state.evidenceStrip) setEvidenceView(state.evidenceStrip, view);
  });
}
for (const [id, offset] of [["release-strip-earlier", -.8], ["release-strip-later", .8]]) {
  $(id).addEventListener("click", () => {
    const entry = state.evidenceStrip;
    if (entry?.view === "release" && entry.releaseRequest?.status !== "loading") {
      loadReleaseFrames(entry, entry.releaseRequest.center + offset, .8);
    }
  });
}
$("release-strip-neighbors").addEventListener("click", () => {
  const entry = state.evidenceStrip;
  const request = entry?.releaseRequest;
  if (entry?.view === "release" && request && request.status !== "loading") {
    loadReleaseFrames(entry, entry.selectedRelease ?? request.center, request.span === 0 ? .8 : 0);
  }
});
stripZoom.addEventListener("click", () => {
  const entry = state.evidenceStrip;
  if (!entry || stripPanel.dataset.state !== "ready") return;
  const zoom = stripPanel.toggleAttribute("data-zoom");
  stripZoom.setAttribute("aria-pressed", String(zoom));
  stripZoom.textContent = zoom ? "Fit frames" : "Zoom frames";
  if (entry.view === "release") noteReleaseEvidence("zoom", entry.releaseRequest, evidenceLayout(releaseFrames));
  else noteEvidence("zoom", entry, evidenceLayout());
});
$("outcome-strip-close").addEventListener("click", () => {
  const trigger = state.evidenceStrip?.trigger;
  if (!trigger) return;
  closeEvidenceStrip();
  const button = $(trigger);
  (button.hidden || button.disabled ? $("live-heading") : button).focus({ preventScroll: true });
});
bindReleaseAction($("review-outcome"), () => ({
  review: state.liveReview, revision: state.liveReview?.bookmarkRevision, pin: state.liveReview?.pinnedId
}), ({ review, revision, pin }) => {
  if (!review || review !== state.liveReview || pin !== review.pinnedId) return;
  const plan = currentBookmarkPlan(review);
  if (revision === review.bookmarkRevision) beginOutcome(releaseOutcome(review, plan), "review-outcome");
});
bindReleaseAction($("review-cue-outcome"), () => ({
  review: state.liveReview, shotId: state.liveReview?.cueId, version: state.liveReview?.cueVersion
}), ({ review, shotId, version }) => {
  if (!review || review !== state.liveReview || version !== review.cueVersion) return;
  const shot = currentLiveCue(review);
  if (shot?.id === shotId) beginOutcome(cueOutcome(shot), "review-cue-outcome");
});
$("outcome-replay").addEventListener("click", replayOutcome);
$("outcome-back").addEventListener("click", () => stepOutcome(-.1));
$("outcome-forward").addEventListener("click", () => stepOutcome(.1));
$("outcome-flight").addEventListener("click", () => {
  const inspection = state.outcomeInspection;
  if (inspection?.mode !== "cue") return;
  inspection.flight = !inspection.flight;
  refreshLiveReview();
  replayOutcome();
});
$("outcome-rate").addEventListener("click", () => {
  if (state.outcomeInspection) video.playbackRate = video.playbackRate === .5 ? 1 : .5;
});
$("outcome-zoom").addEventListener("click", () => {
  if (!state.outcomeInspection) return;
  video.toggleAttribute("data-outcome-zoom");
  refreshLiveReview();
});
function exitOutcome() {
  const trigger = state.outcomeInspection?.trigger;
  if (!trigger) return;
  closeOutcome({ returnToCursor: true });
  const button = $(trigger);
  (button.hidden || button.disabled ? $("live-heading") : button).focus({ preventScroll: true });
}
$("outcome-exit").addEventListener("click", exitOutcome);
$("live-review").addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.outcomeInspection) {
    event.preventDefault();
    exitOutcome();
  }
  if (event.repeat && event.target instanceof HTMLButtonElement && ["Enter", " "].includes(event.key)) {
    event.preventDefault();
  }
});
$("replay-cue").addEventListener("click", playCue);
$("add-shot").addEventListener("click", () => openEditor());
$("close-editor").addEventListener("click", () => closeEditor());
$("use-playhead").addEventListener("click", () => {
  timeInput.value = String(playheadForInput());
});
$("shot-kind").addEventListener("change", refreshEditor);
$("confirm-shot").addEventListener("click", () => saveDraft("confirmed"));
$("dismiss-shot").addEventListener("click", () => saveDraft("dismissed"));
$("restore-suggestion").addEventListener("click", () => saveDraft("candidate"));
form.addEventListener("submit", (event) => {
  event.preventDefault();
  saveDraft();
});
editor.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !state.saving && !state.draft?.pending) closeEditor();
});

bootstrap();
