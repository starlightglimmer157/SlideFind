// Indexing jobs: start one, poll GET /api/jobs/{id} every second until it
// finishes, then show the full report from GET /api/jobs/{id}/report.
// While the server is unreachable, polling continues with a growing delay.

import { el, plural, setChildren } from "./dom.js";
import { folderName } from "./store.js";

export const POLL_INTERVAL_MS = 1000;
export const MAX_RETRY_DELAY_MS = 8000;
const TERMINAL = new Set(["completed", "failed"]);
const MAX_LISTED_ERRORS = 50;

const STATE_LABELS = {
  pending: "Waiting to start",
  running: "Indexing",
  completed: "Completed",
  failed: "Failed",
};

export function isFinished(job) {
  return TERMINAL.has(job.state);
}

/** "Completed", "Completed with 2 problems", "Failed", ... */
export function stateLabel(job) {
  if (job.state === "completed" && job.failed > 0) {
    return `Completed with ${plural(job.failed, "problem", "problems")}`;
  }
  return STATE_LABELS[job.state] || job.state;
}

function stateTone(job) {
  if (job.state === "failed") return "error";
  if (job.state === "completed") return job.failed > 0 ? "warning" : "success";
  return "busy";
}

function progress(job) {
  if (job.total > 0) {
    return el(
      "div",
      { className: "progress" },
      el("progress", { max: job.total, value: job.done, attrs: { "aria-label": "Files processed" } }),
      el("p", { className: "progress__label" }, `${job.done.toLocaleString("en-US")} of ${plural(job.total, "file", "files")}`),
    );
  }
  return el(
    "div",
    { className: "progress" },
    el("progress", { attrs: { "aria-label": "Scanning the folder" } }),
    el("p", { className: "progress__label" }, "Scanning the folder…"),
  );
}

function errorList(errors) {
  if (!errors || errors.length === 0) return null;
  const shown = errors.slice(0, MAX_LISTED_ERRORS);
  return el(
    "details",
    { className: "job__errors", open: errors.length <= 5 },
    el("summary", {}, `${plural(errors.length, "file problem", "file problems")}`),
    el("ul", {}, shown.map((line) => el("li", {}, line))),
    errors.length > shown.length
      ? el("p", { className: "muted" }, `…and ${errors.length - shown.length} more.`)
      : null,
  );
}

function countsTable(report) {
  const rows = [
    ["Supported files found", report.total],
    ["Read and indexed", report.indexed],
    ["Unchanged, not read again", report.skipped],
    ["Linked to identical indexed content", report.relinked],
    ["Duplicate copies", report.duplicates],
    ["Could not be indexed", report.failed],
    ["Other files ignored", report.unsupported],
    ["Removed (no longer in the folder)", report.removed],
  ].filter(([, value]) => Number.isFinite(value)); // only counters the server sent
  return el(
    "table",
    { className: "counts" },
    el("caption", { className: "visually-hidden" }, "Indexing results"),
    el(
      "tbody",
      {},
      rows.map(([label, value]) =>
        el("tr", {}, el("th", { attrs: { scope: "row" } }, label), el("td", {}, Number(value).toLocaleString("en-US"))),
      ),
    ),
  );
}

/**
 * The indexing panel. `schedule(fn, ms)` is injectable for tests.
 * `onFinished(report, collection)` runs once per job when it finishes.
 */
export function createJobMonitor({
  api,
  store,
  body,
  onFinished = () => {},
  onNetworkError = () => {},
  onNetworkRestored = () => {},
  schedule = (fn, ms) => setTimeout(fn, ms),
}) {
  let active = null; // {job, collection, timer, retryDelay}

  function header(job, collection) {
    return el(
      "div",
      { className: "job__header" },
      el("p", { className: `pill pill--${stateTone(job)}` }, el("span", { className: "pill__dot", attrs: { "aria-hidden": "true" } }), stateLabel(job)),
      el("p", { className: "job__folder" }, el("strong", {}, folderName(collection.root)), el("span", { className: "muted" }, ` · job ${job.id}${job.full ? " · full re-index" : ""}`)),
    );
  }

  function renderRunning(job, collection, note) {
    setChildren(
      body,
      header(job, collection),
      progress(job),
      job.skipped || job.failed
        ? el("p", { className: "muted" }, `${plural(job.skipped, "file", "files")} unchanged · ${job.failed} failed so far`)
        : null,
      note ? el("p", { className: "inline-warning", attrs: { role: "status" } }, note) : null,
      errorList(job.errors),
    );
  }

  function renderFinished(report, collection) {
    setChildren(
      body,
      header(report, collection),
      report.state === "failed"
        ? el("p", { className: "inline-error" }, "Indexing stopped before it finished. The index keeps its previous contents; fix the problem below and index again.")
        : null,
      report.complete === false
        ? el("p", { className: "inline-warning" }, "Some subfolders could not be read. Their earlier results were kept.")
        : null,
      countsTable(report),
      errorList(report.errors),
      report.finished_at ? el("p", { className: "muted job__time" }, `Finished ${new Date(report.finished_at).toLocaleString()}`) : null,
    );
  }

  function renderStartError(error, collection) {
    let message = error.message;
    if (error.code === "job_conflict") message = "Another indexing job is still running. Wait for it to finish, then try again.";
    if (error.code === "root_unavailable") message = `The folder ${collection.root} can't be found. Check that it still exists and is accessible.`;
    if (error.code === "network_error") message = "Can't reach the SlideFind server.";
    setChildren(body, el("p", { className: "inline-error", attrs: { role: "alert" } }, message));
  }

  async function finish(job, collection) {
    store.set({ jobRunning: false });
    let report;
    try {
      report = await api.getJobReport(job.id);
    } catch {
      report = job; // show the counters the status already has, nothing invented
    }
    renderFinished(report, collection);
    onFinished(report, collection);
  }

  function poll(run) {
    run.timer = schedule(async () => {
      if (active !== run) return;
      try {
        const job = await api.getJob(run.job.id);
        if (active !== run) return;
        if (run.retryDelay !== POLL_INTERVAL_MS) onNetworkRestored();
        run.retryDelay = POLL_INTERVAL_MS;
        run.job = { ...run.job, ...job };
        if (isFinished(job)) {
          active = null;
          await finish(run.job, run.collection);
          return;
        }
        renderRunning(run.job, run.collection);
        poll(run);
      } catch (error) {
        if (active !== run) return;
        if (error.code === "not_found") {
          active = null;
          store.set({ jobRunning: false });
          setChildren(
            body,
            el("p", { className: "inline-warning", attrs: { role: "alert" } },
              "The server no longer knows this job, probably because it was restarted. Index the folder again to be sure it is up to date."),
          );
          return;
        }
        if (error.code === "network_error") onNetworkError(error);
        run.retryDelay = Math.min(run.retryDelay * 2, MAX_RETRY_DELAY_MS);
        renderRunning(run.job, run.collection, "Lost contact with the server. Retrying…");
        poll(run);
      }
    }, run.retryDelay);
  }

  /** Start indexing `collection`. Resolves to the job, or null if refused. */
  async function start(collection, { full = false } = {}) {
    if (active) return null;
    store.set({ jobRunning: true });
    setChildren(body, el("p", { className: "muted" }, `Starting indexing of ${folderName(collection.root)}…`));
    try {
      const job = await api.startIndexing(collection.id, { full });
      const run = { job: { ...job, full }, collection, timer: null, retryDelay: POLL_INTERVAL_MS };
      active = run;
      renderRunning(run.job, collection);
      poll(run);
      return job;
    } catch (error) {
      store.set({ jobRunning: false });
      if (error.code === "network_error") onNetworkError(error);
      renderStartError(error, collection);
      return null;
    }
  }

  return { start, isActive: () => active !== null, activeJob: () => (active ? active.job : null) };
}
