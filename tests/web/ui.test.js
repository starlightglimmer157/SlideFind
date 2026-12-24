// Unit and UI tests for slidefind/web, run in a real browser against the real
// index.html markup, with a fake fetch and a hand-driven scheduler.

import { ApiError, ROUTES, buildPath, createApi, fileUrl, searchParams } from "/client.js";
import { el, highlightSegments, highlighted } from "/dom.js";
import { renderResult, snippetSource, unitLabel } from "/results.js";
import { formatHash, parseHash } from "/router.js";
import { folderName } from "/store.js";
import { startApp, HEALTH_RETRY_MS } from "/app.js";
import { POLL_INTERVAL_MS, stateLabel } from "/jobs.js";
import {
  apiError,
  assert,
  eq,
  fakeFetch,
  fakeWindow,
  json,
  manualScheduler,
  mountIndex,
  rejects,
  settle,
  test,
} from "./testkit.js";

// --- sample API data (shapes copied from real responses) -------------------------

const LIB = { id: 1, root: "C:\\Users\\me\\Lectures" };
const NOTES = { id: 2, root: "/home/me/notes/" };

const PDF_HIT = {
  document_id: 1,
  document_name: "sample-duplicate.pdf",
  document_title: "SlideFind PDF Fixture",
  paths: ["sample-duplicate.pdf", "sample.pdf"],
  file_type: "pdf",
  unit_kind: "page",
  unit_number: 1,
  section: "",
  score: 0.42543208633425306,
  snippet: {
    text: "Dijkstra finds shortest paths in a weighted graph. Technical tokens: C++ TCP/IP O(n log n).",
    highlights: [[69, 72]],
    field: "body",
  },
  explanation: [{ term: "c++", idf: 1.2039728043259361, weighted_tf: 0.6557377049180328, score: 0.42543208633425306 }],
};

const SLIDE_HIT = {
  document_id: 2,
  document_name: "sample.pptx",
  document_title: "SlideFind PPTX Fixture",
  paths: ["sample.pptx"],
  file_type: "pptx",
  unit_kind: "slide",
  unit_number: 1,
  section: "Graph Search",
  score: 0.3664265056644153,
  snippet: { text: "Speaker note: compare the priority queue implementations.", highlights: [[26, 40]], field: "notes" },
  explanation: [
    { term: "prioriti", idf: 1.2039728043259361, weighted_tf: 0.21538461538461537, score: 0.18321325283220766 },
    { term: "queue", idf: 1.2039728043259361, weighted_tf: 0.21538461538461537, score: 0.18321325283220766 },
  ],
};

const page = (results, total = results.length) => json(200, { total, took_ms: 1.5, results });

function job(state, extra = {}) {
  return { id: 7, state, total: 0, done: 0, skipped: 0, failed: 0, errors: [], ...extra };
}

function report(state, extra = {}) {
  return {
    ...job(state),
    finished: state === "completed" || state === "failed",
    collection_id: 1,
    full: false,
    indexed: 0,
    relinked: 0,
    duplicates: 0,
    unsupported: 0,
    removed: 0,
    documents_deleted: 0,
    complete: true,
    current: null,
    issues: [],
    created_at: "2026-12-24T10:00:00+00:00",
    finished_at: state === "completed" || state === "failed" ? "2026-12-24T10:00:05+00:00" : null,
    ...extra,
  };
}

const $ = (id) => document.getElementById(id);
const text = (id) => $(id).textContent.replace(/\s+/g, " ").trim();

async function boot(routes = {}, { hash = "", collections = [LIB, NOTES] } = {}) {
  await mountIndex();
  const fake = fakeFetch({
    "GET /api/health": json(200, { status: "ok", version: "0.1.0" }),
    "GET /api/collections": json(200, collections),
    ...routes,
  });
  const clock = manualScheduler();
  const win = fakeWindow(hash);
  const app = startApp({ fetchImpl: fake.fetchImpl, schedule: clock.schedule, win });
  await app.ready;
  await settle();
  return { app, fake, clock, win };
}

async function submitSearch(query) {
  $("query").value = query;
  $("search-submit").click();
  await settle();
}

function cards() {
  return Array.from(document.querySelectorAll("#search-results .result"));
}

// --- client.js ---------------------------------------------------------------------

test("route templates expand with encoded parameters", () => {
  eq(buildPath(ROUTES.collection, { collection_id: 3 }), "/api/collections/3");
  eq(buildPath(ROUTES.unit, { document_id: 4, unit_number: 12 }), "/api/documents/4/units/12");
  eq(buildPath(ROUTES.job, { job_id: "a/b" }), "/api/jobs/a%2Fb");
  eq(fileUrl(5, 3), "/api/documents/5/file#page=3");
  eq(fileUrl(5), "/api/documents/5/file");
});

test("search parameters send the query exactly as typed", () => {
  const raw = '  dijkstra  "priority queue" C++ & x=1 ';
  const params = searchParams({ collectionId: 2, q: raw, limit: 10 });
  eq(params.get("q"), raw);
  eq(params.get("collection_id"), "2");
  eq(params.get("limit"), "10");
  assert(!params.has("type") && !params.has("name") && !params.has("offset"), params.toString());
  const all = searchParams({ collectionId: 2, q: "x", type: "pptx", name: "week 3", limit: 20, offset: 40 });
  eq(Object.fromEntries(all), { collection_id: "2", q: "x", type: "pptx", name: "week 3", limit: "20", offset: "40" });
});

test("successful requests return the JSON body and send JSON bodies", async () => {
  const fake = fakeFetch({ "POST /api/collections": json(201, LIB), "POST /api/collections/1/index": json(202, job("pending")) });
  const api = createApi(fake.fetchImpl);
  eq(await api.createCollection("C:\\x"), LIB);
  eq(fake.calls[0].body, { root: "C:\\x" });
  eq(fake.calls[0].headers["Content-Type"], "application/json");
  await api.startIndexing(1, { full: true });
  eq(fake.calls[1].search, "?full=true");
  await api.startIndexing(1);
  eq(fake.calls[2].search, "");
});

test("API errors keep the server's status, code and message", async () => {
  const fake = fakeFetch({ "GET /api/collections/9": apiError(404, "not_found", "collection 9 does not exist") });
  await rejects(createApi(fake.fetchImpl).getCollection(9), (error) => {
    assert(error instanceof ApiError, "ApiError");
    eq([error.status, error.code, error.message], [404, "not_found", "collection 9 does not exist"]);
  });
});

test("non-JSON and malformed answers become bad_response errors", async () => {
  const fake = fakeFetch({
    "GET /api/collections": { status: 502, body: "<html>Bad Gateway</html>", contentType: "text/html" },
    "GET /api/health": { status: 200, body: "ok", contentType: "text/plain" },
    "GET /api/jobs/1": { status: 500, body: "{not json", contentType: "application/json" },
    "GET /api/jobs/2": json(400, { detail: "not our shape" }),
  });
  const api = createApi(fake.fetchImpl);
  await rejects(api.listCollections(), (e) => eq([e.status, e.code, e.message], [502, "bad_response", "The server answered with HTTP 502."]));
  await rejects(api.health(), (e) => eq([e.status, e.code], [200, "bad_response"]));
  await rejects(api.getJob(1), (e) => eq([e.status, e.code], [500, "bad_response"]));
  await rejects(api.getJob(2), (e) => eq([e.status, e.code], [400, "bad_response"]));
});

test("an unreachable server is a network_error", async () => {
  const fake = fakeFetch({ "GET /api/health": { network: true } });
  await rejects(createApi(fake.fetchImpl).health(), (e) => {
    eq([e.status, e.code], [0, "network_error"]);
    assert(e.isNetworkError);
  });
});

// --- dom.js and results.js -----------------------------------------------------------

test("highlight offsets are code points, clipped and never overlapping", () => {
  eq(highlightSegments("ab😀cd", [[2, 3]]), [
    { text: "ab", marked: false },
    { text: "😀", marked: true },
    { text: "cd", marked: false },
  ]);
  eq(highlightSegments("héllo wörld", [[6, 11], [0, 5]]).filter((s) => s.marked).map((s) => s.text), ["héllo", "wörld"]);
  eq(highlightSegments("abc", [[1, 99], [0, 2], [-5, 1], [2, 2], "x"]), [
    { text: "a", marked: true },
    { text: "bc", marked: true },
  ]);
  eq(highlightSegments("abc", undefined), [{ text: "abc", marked: false }]);
  const fragment = highlighted(PDF_HIT.snippet.text, PDF_HIT.snippet.highlights);
  const holder = el("p", {}, fragment);
  eq(Array.from(holder.querySelectorAll("mark")).map((m) => m.textContent), ["C++"]);
  eq(holder.textContent, PDF_HIT.snippet.text);
});

test("el() inserts strings as text, never as markup", () => {
  const node = el("p", { className: "x", attrs: { title: '"><b>' } }, "<img src=x onerror=alert(1)>", el("span", {}, "<b>bold</b>"));
  eq(node.querySelectorAll("img, b").length, 0);
  eq(node.textContent, "<img src=x onerror=alert(1)><b>bold</b>");
  eq(node.getAttribute("title"), '"><b>');
});

test("a PDF result card shows the page, file, highlighted snippet and explanation", () => {
  const card = renderResult(PDF_HIT, { api: createApi(fakeFetch().fetchImpl) });
  eq(card.querySelector(".badge").textContent, "PDFPage 1");
  assert(card.querySelector(".badge--page"), "page badge class");
  eq(card.querySelector(".result__title").textContent, "SlideFind PDF Fixture"); // no section: the document title
  eq(card.querySelector(".result__file").textContent, "sample-duplicate.pdf");
  assert(!card.querySelector(".result__doc-title"), "the document title is not repeated");
  const untitled = renderResult({ ...PDF_HIT, document_title: "" }, { api: createApi(fakeFetch().fetchImpl) });
  eq(untitled.querySelector(".result__title").textContent, "sample-duplicate.pdf"); // then the file name
  eq(Array.from(card.querySelectorAll(".result__snippet mark")).map((m) => m.textContent), ["C++"]);
  eq(card.querySelector(".result__source").textContent, "Matched in page text");
  eq(card.querySelector(".result__paths").textContent, "Identical copy at: sample.pdf");
  eq(card.querySelector(".result__score").textContent, "score 0.4254");
  const open = card.querySelector(".result__actions a");
  eq([open.getAttribute("href"), open.textContent, open.target], ["/api/documents/1/file#page=1", "Open PDF at page 1", "_blank"]);
  const rows = Array.from(card.querySelectorAll(".explain__table tbody tr")).map((r) => Array.from(r.children).map((c) => c.textContent));
  eq(rows, [["c++", "1.2040", "0.6557", "0.4254"]]);
  eq(card.querySelector(".explain__table tfoot td").textContent, "0.4254");
  eq(card.querySelector("article").getAttribute("aria-label"), "sample-duplicate.pdf, Page 1");
});

test("a slide result card shows the slide title, notes source and a download", () => {
  const card = renderResult(SLIDE_HIT, { api: createApi(fakeFetch().fetchImpl) });
  eq(card.querySelector(".badge").textContent, "PPTXSlide 1");
  assert(card.querySelector(".badge--slide"), "slide badge class");
  eq(card.querySelector(".result__title").textContent, "Graph Search");
  eq(card.querySelector(".result__source").textContent, "Matched in speaker notes");
  eq(card.querySelector(".result__doc-title").textContent, " · SlideFind PPTX Fixture");
  eq(Array.from(card.querySelectorAll("mark")).map((m) => m.textContent), ["priority queue"]);
  assert(!card.querySelector(".result__paths"), "no identical copies");
  const link = card.querySelector(".result__actions a");
  eq([link.getAttribute("href"), link.hasAttribute("download"), link.textContent], ["/api/documents/2/file", true, "Download .pptx"]);
  eq(card.querySelectorAll(".explain__table tbody tr").length, 2);
  eq(unitLabel(SLIDE_HIT), "Slide 1");
  eq(snippetSource({ ...SLIDE_HIT, snippet: { ...SLIDE_HIT.snippet, field: "body" } }), "slide text");
  eq(snippetSource({ ...SLIDE_HIT, snippet: { ...SLIDE_HIT.snippet, field: "title" } }), "slide title");
});

test("hostile document text is rendered literally", () => {
  const evil = "<img src=x onerror=window.__pwned=1><script>window.__pwned=2</script>";
  const card = renderResult(
    {
      ...PDF_HIT,
      document_name: `${evil}.pdf`,
      document_title: evil,
      section: `<b>${evil}</b>`,
      paths: [`${evil}.pdf`, `dir/${evil}.pdf`],
      snippet: { text: `before ${evil} after`, highlights: [[7, 12]], field: "body" },
      explanation: [{ term: evil, idf: 1, weighted_tf: 1, score: 1 }],
    },
    { api: createApi(fakeFetch().fetchImpl) },
  );
  document.body.appendChild(card);
  eq(card.querySelectorAll("img, script, b").length, 0);
  assert(card.querySelector(".result__title").textContent.includes("<script>"), "title shown literally");
  eq(card.querySelector("mark").textContent, "<img ");
  assert(window.__pwned === undefined, "no script ran");
  card.remove();
});

test("the unit text button loads the page text once", async () => {
  const fake = fakeFetch({ "GET /api/documents/2/units/1": json(200, { document_id: 2, unit_kind: "slide", unit_number: 1, text: "Graph Search\n\n<b>notes</b>" }) });
  const card = renderResult(SLIDE_HIT, { api: createApi(fake.fetchImpl) });
  const button = card.querySelector(".result__actions button");
  eq([button.textContent, button.getAttribute("aria-expanded")], ["Show slide text", "false"]);
  button.click();
  await settle();
  eq(card.querySelector(".unit-text__body").textContent, "Graph Search\n\n<b>notes</b>");
  eq(card.querySelectorAll(".unit-text b").length, 0);
  eq(button.getAttribute("aria-expanded"), "true");
  button.click();
  assert(card.querySelector(".unit-text").hidden, "collapsed");
  button.click();
  await settle();
  eq(fake.callsTo("GET /api/documents/2/units/1").length, 1);
});

test("hash routes keep the view and the selected folder", () => {
  eq(parseHash("#/library?collection=2"), { view: "library", collectionId: 2 });
  eq(parseHash("#/search"), { view: "search", collectionId: null });
  eq(parseHash(""), { view: "search", collectionId: null });
  eq(parseHash("#/nope?collection=0"), { view: "search", collectionId: null });
  eq(parseHash("#/search?collection=2x"), { view: "search", collectionId: null });
  eq(formatHash({ view: "library", collectionId: 3 }), "#/library?collection=3");
  eq(formatHash({ view: "search", collectionId: null }), "#/search");
  eq(folderName("C:\\Users\\me\\Lectures"), "Lectures");
  eq(folderName("/home/me/notes/"), "notes");
  eq(folderName("C:\\"), "C:");
});

// --- the whole page ------------------------------------------------------------------

test("start-up connects, lists folders and selects the first", async () => {
  const { fake, win } = await boot();
  eq(text("server-status"), "Connected");
  assert($("server-banner").hidden, "no offline banner");
  const options = Array.from($("collection-select").options).map((o) => [o.value, o.textContent, o.title]);
  eq(options, [["1", "Lectures", LIB.root], ["2", "notes", NOTES.root]]);
  eq($("collection-select").value, "1");
  eq(win.location.hash, "#/search?collection=1");
  eq(fake.calls.map((c) => `${c.method} ${c.path}`), ["GET /api/health", "GET /api/collections"]);
  assert(text("search-results").includes("Search Lectures"), text("search-results"));
  eq(document.querySelector('[data-view-link="library"]').getAttribute("href"), "#/library?collection=1");
});

test("a folder in the URL is selected on start-up", async () => {
  const { win } = await boot({}, { hash: "#/library?collection=2" });
  eq($("collection-select").value, "2");
  assert($("view-search").hidden && !$("view-library").hidden, "library view shown");
  eq(win.location.hash, "#/library?collection=2");
  assert(document.querySelector(".folder--selected .folder__path").textContent === NOTES.root);
});

test("while the folders load, the search area says so", async () => {
  await mountIndex();
  let release;
  const pending = new Promise((resolve) => (release = resolve));
  const fake = fakeFetch({
    "GET /api/health": json(200, { status: "ok", version: "0.1.0" }),
    "GET /api/collections": () => pending.then(() => json(200, [LIB])),
  });
  const app = startApp({ fetchImpl: fake.fetchImpl, schedule: manualScheduler().schedule, win: fakeWindow() });
  await settle();
  eq(text("server-status"), "Connected");
  eq(text("search-status"), "Loading folders…");
  eq($("collection-select").options[0].textContent, "Loading…");
  release();
  await app.ready;
  await settle();
  eq(text("search-status"), "");
  assert(text("search-results").includes("Search Lectures"), text("search-results"));
});

test("with no folders the search page explains what to do", async () => {
  const { fake } = await boot({}, { collections: [] });
  assert($("collection-select").disabled, "picker disabled");
  eq($("collection-select").options[0].textContent, "No folders yet");
  assert(text("search-results").includes("Add a folder to search"), text("search-results"));
  await submitSearch("dijkstra");
  eq(fake.callsTo("GET /api/search").length, 0);
  eq(text("collection-list"), "No folders yet. Add one above to start.");
});

test("submitting a search sends the query as typed and renders page and slide results", async () => {
  const { fake } = await boot({ "GET /api/search": page([SLIDE_HIT, PDF_HIT]) });
  await submitSearch('dijkstra "priority queue" ');
  const [call] = fake.callsTo("GET /api/search");
  eq(call.params, { collection_id: "1", q: 'dijkstra "priority queue" ', limit: "10" });
  eq(cards().length, 2);
  eq(text("search-status"), "2 pages and slides match “dijkstra \"priority queue\" ” in Lectures");
  eq(cards().map((c) => c.querySelector(".badge").textContent), ["PPTXSlide 1", "PDFPage 1"]);
  eq(document.querySelector("#search-results ol").getAttribute("start"), "1");
  eq($("search-results").getAttribute("aria-busy"), "false");
});

test("filters and the page size go to the server; changing them searches again", async () => {
  const { fake } = await boot({ "GET /api/search": page([PDF_HIT]) });
  $("filter-type").value = "pdf";
  $("filter-name").value = "week 1";
  $("filter-limit").value = "20";
  await submitSearch("C++");
  eq(fake.callsTo("GET /api/search")[0].params, { collection_id: "1", q: "C++", type: "pdf", name: "week 1", limit: "20" });
  $("filter-type").value = "pptx";
  $("filter-type").dispatchEvent(new Event("change"));
  await settle();
  eq(fake.callsTo("GET /api/search")[1].params.type, "pptx");
  eq(text("search-status"), "1 page or slide matches “C++” in Lectures");
});

test("a blank query does not call the server", async () => {
  const { fake } = await boot();
  await submitSearch("   ");
  eq(fake.callsTo("GET /api/search").length, 0);
  eq(text("search-status"), "Type something to search for.");
  assert(document.activeElement === $("query"), "focus returns to the search box");
});

test("no results shows a designed empty state", async () => {
  await boot({ "GET /api/search": page([]) });
  await submitSearch('"search graph"');
  eq(cards().length, 0);
  eq(text("search-status"), "No pages or slides match “\"search graph\"” in Lectures.");
  assert(text("search-results").includes("No matches"), text("search-results"));
  assert(text("search-results").includes("word for word"), "phrase hint");
});

test("search errors are shown with the server's explanation", async () => {
  await boot({ "GET /api/search": apiError(400, "query_too_long", "query is 600 characters long; the limit is 500") });
  await submitSearch("x".repeat(400));
  eq(text("search-status"), "That query is too long");
  assert(document.querySelector("#search-results [role=alert]"), "alert role");
  assert(text("search-results").includes("limited to 500 characters"));
});

test("a server error message is shown as sent", async () => {
  await boot({ "GET /api/search": apiError(500, "storage_error", "The index database could not be read or written.") });
  await submitSearch("dijkstra");
  eq(text("search-status"), "Search failed");
  assert(text("search-results").includes("The index database could not be read or written."));
});

test("only the newest search's answer is shown", async () => {
  let releaseSlow;
  const slow = new Promise((resolve) => (releaseSlow = resolve));
  const { fake } = await boot({
    "GET /api/search": (call) => (call.params.q === "slow" ? slow.then(() => page([PDF_HIT])) : page([SLIDE_HIT])),
  });
  $("query").value = "slow";
  $("search-submit").click();
  await settle();
  await submitSearch("fast");
  releaseSlow();
  await settle();
  eq(fake.callsTo("GET /api/search").length, 2);
  eq(cards().map((c) => c.querySelector(".result__title").textContent), ["Graph Search"]);
  assert(text("search-status").includes("“fast”"), text("search-status"));
});

test("paging moves the offset by the page size", async () => {
  const many = Array.from({ length: 10 }, (_, i) => ({ ...PDF_HIT, unit_number: i + 1 }));
  const { fake } = await boot({ "GET /api/search": (call) => page(call.params.offset === "20" ? many.slice(0, 5) : many, 25) });
  await submitSearch("graph");
  assert(!$("search-pager").hidden, "pager shown");
  eq([$("page-prev").disabled, $("page-next").disabled, text("page-label")], [true, false, "Page 1 of 3"]);
  assert(text("search-status").includes("showing 1–10"), text("search-status"));
  $("page-next").click();
  await settle();
  $("page-next").click();
  await settle();
  eq(fake.callsTo("GET /api/search").map((c) => c.params.offset), [undefined, "10", "20"]);
  eq([$("page-next").disabled, text("page-label")], [true, "Page 3 of 3"]);
  eq(document.querySelector("#search-results ol").getAttribute("start"), "21");
  $("page-prev").click();
  await settle();
  eq(fake.callsTo("GET /api/search")[3].params.offset, "10");
});

test("Clear empties the query, filters and results", async () => {
  await boot({ "GET /api/search": page([PDF_HIT]) });
  $("filter-name").value = "x";
  await submitSearch("C++");
  $("search-clear").click();
  await settle();
  eq([$("query").value, $("filter-name").value, cards().length], ["", "", 0]);
  assert(text("search-results").includes("Search Lectures"));
});

test("switching folders repeats the current search in the new folder", async () => {
  const { fake, win } = await boot({ "GET /api/search": page([PDF_HIT]) });
  await submitSearch("C++");
  $("collection-select").value = "2";
  $("collection-select").dispatchEvent(new Event("change"));
  await settle();
  const calls = fake.callsTo("GET /api/search");
  eq(calls.map((c) => [c.params.collection_id, c.params.q]), [["1", "C++"], ["2", "C++"]]);
  eq(win.location.hash, "#/search?collection=2");
  assert(text("search-status").endsWith("in notes"), text("search-status"));
});

test("navigation links switch views and keep the selected folder", async () => {
  const { win } = await boot();
  win.navigate("#/library?collection=1");
  await settle();
  assert(!$("view-library").hidden && $("view-search").hidden, "library shown");
  eq(document.querySelector('[data-view-link="library"]').getAttribute("aria-current"), "page");
  eq(document.title, "Library · Lectures · SlideFind");
  win.navigate("#/search?collection=2");
  await settle();
  eq($("collection-select").value, "2");
  assert(!$("view-search").hidden, "search shown");
});

// --- folders --------------------------------------------------------------------------

test("adding a folder validates, registers, selects and starts indexing", async () => {
  const created = { id: 3, root: "D:\\Slides" };
  const { fake } = await boot({
    "GET /api/collections": [json(200, [LIB]), json(200, [LIB, created])],
    "POST /api/collections": json(201, created),
    "POST /api/collections/3/index": json(202, job("pending")),
  });
  $("add-folder-submit").click();
  await settle();
  eq(text("folder-error"), "Enter the full path of a folder.");
  eq($("folder-path").getAttribute("aria-invalid"), "true");
  eq(fake.callsTo("POST /api/collections").length, 0);

  $("folder-path").value = "D:\\Slides\\";
  $("add-folder-submit").click();
  await settle();
  eq(fake.callsTo("POST /api/collections")[0].body, { root: "D:\\Slides\\" });
  eq(text("folder-error"), "");
  eq($("collection-select").value, "3");
  eq(fake.callsTo("POST /api/collections/3/index").length, 1);
  assert(text("job-body").includes("Waiting to start"), text("job-body"));
  eq($("folder-path").value, "");
});

test("the server's reason for refusing a folder is shown", async () => {
  const { fake } = await boot({
    "POST /api/collections": apiError(400, "invalid_root", "collection root is not available: X:\\nope"),
  });
  $("folder-path").value = "X:\\nope";
  $("add-folder-submit").click();
  await settle();
  eq(text("folder-error"), "That folder can't be used: collection root is not available: X:\\nope");
  eq(fake.callsTo("POST /api/collections/1/index").length, 0);
  fake.on("POST /api/collections", apiError(409, "already_registered", "this folder is already collection 1"));
  $("add-folder-submit").click();
  await settle();
  eq(text("folder-error"), "That folder is already in the library: this folder is already collection 1");
});

test("indexing is polled every second until it completes, then the report is shown", async () => {
  const { fake, clock } = await boot({
    "GET /api/search": page([PDF_HIT]),
    "POST /api/collections/1/index": json(202, job("pending")),
    "GET /api/jobs/7": [
      json(200, job("running", { total: 0 })),
      json(200, job("running", { total: 4, done: 1 })),
      json(200, job("completed", { total: 4, done: 4, failed: 1, errors: ["corrupt.pdf: not a valid PDF"] })),
    ],
    "GET /api/jobs/7/report": json(200, report("completed", { total: 4, done: 4, failed: 1, indexed: 2, relinked: 1, duplicates: 1, errors: ["corrupt.pdf: not a valid PDF"] })),
  });
  await submitSearch("C++");
  document.querySelector('.folder__actions [aria-label^="Index Lectures"]').click();
  await settle();
  eq(fake.callsTo("POST /api/collections/1/index")[0].search, "");
  assert(document.querySelector('.folder__actions [aria-label^="Index Lectures"]').disabled, "buttons disabled while running");

  await clock.step();
  assert(text("job-body").includes("Scanning the folder"), text("job-body"));
  await clock.step();
  assert(text("job-body").includes("1 of 4 files"), text("job-body"));
  eq(document.querySelector("#job-body progress").value, 1);
  await clock.step();
  assert(text("job-body").startsWith("Completed with 1 problem"), text("job-body"));
  const counts = Object.fromEntries(Array.from(document.querySelectorAll("#job-body .counts tr")).map((r) => [r.cells[0].textContent, r.cells[1].textContent]));
  eq(counts["Read and indexed"], "2");
  eq(counts["Linked to identical indexed content"], "1");
  assert(text("job-body").includes("corrupt.pdf: not a valid PDF"));
  eq(clock.delays.slice(0, 3), [POLL_INTERVAL_MS, POLL_INTERVAL_MS, POLL_INTERVAL_MS]);
  eq(clock.pending, 0); // polling stopped
  eq(fake.callsTo("GET /api/jobs/7").length, 3);
  eq(fake.callsTo("GET /api/search").length, 2); // the search was refreshed with the new index
  assert(!document.querySelector('.folder__actions [aria-label^="Index Lectures"]').disabled, "buttons enabled again");
});

test("full re-index asks for full=true", async () => {
  const { fake } = await boot({ "POST /api/collections/2/index": json(202, job("pending")) }, { hash: "#/library?collection=2" });
  document.querySelector('.folder__actions [aria-label^="Re-read every file in notes"]').click();
  await settle();
  eq(fake.callsTo("POST /api/collections/2/index")[0].search, "?full=true");
  assert(text("job-body").includes("full re-index"), text("job-body"));
});

test("a failed job is shown as failed with its errors", async () => {
  const { clock } = await boot({
    "POST /api/collections/1/index": json(202, job("pending")),
    "GET /api/jobs/7": json(200, job("failed", { errors: [".: indexing failed: RootUnavailableError: gone"] })),
    "GET /api/jobs/7/report": json(200, report("failed", { errors: [".: indexing failed: RootUnavailableError: gone"] })),
  });
  document.querySelector('.folder__actions [aria-label^="Index Lectures"]').click();
  await settle();
  await clock.step();
  eq(document.querySelector("#job-body .pill").textContent, "Failed");
  assert(document.querySelector("#job-body .pill--error"), "error tone");
  assert(text("job-body").includes("Indexing stopped before it finished"), text("job-body"));
  assert(text("job-body").includes(".: indexing failed: RootUnavailableError: gone"));
  eq(clock.pending, 0);
  eq(stateLabel(job("completed")), "Completed");
});

test("a refused job start explains why", async () => {
  await boot({ "POST /api/collections/1/index": apiError(409, "job_conflict", "indexing job 3 is already running") });
  document.querySelector('.folder__actions [aria-label^="Index Lectures"]').click();
  await settle();
  eq(text("job-body"), "Another indexing job is still running. Wait for it to finish, then try again.");
  assert(!document.querySelector('.folder__actions [aria-label^="Index Lectures"]').disabled, "buttons enabled");
});

test("polling survives a server outage with growing delays", async () => {
  const { clock } = await boot({
    "POST /api/collections/1/index": json(202, job("pending")),
    "GET /api/jobs/7": [{ network: true }, { network: true }, json(200, job("completed", { total: 1, done: 1 }))],
    "GET /api/jobs/7/report": json(200, report("completed", { total: 1, done: 1, indexed: 1 })),
  });
  document.querySelector('.folder__actions [aria-label^="Index Lectures"]').click();
  await settle();
  await clock.step(); // first poll fails
  assert(text("job-body").includes("Lost contact with the server. Retrying…"), text("job-body"));
  assert(!$("server-banner").hidden, "offline banner");
  eq(text("server-status"), "Server offline");
  await clock.step(); // the health check and the second poll both run
  await clock.step();
  await clock.step();
  assert(text("job-body").startsWith("Completed"), text("job-body"));
  eq(text("server-status"), "Connected");
  const pollDelays = clock.delays.filter((d) => d !== HEALTH_RETRY_MS);
  eq(pollDelays.slice(0, 3), [1000, 2000, 4000]);
});

test("a job unknown to the server (after a restart) stops polling", async () => {
  const { clock } = await boot({
    "POST /api/collections/1/index": json(202, job("pending")),
    "GET /api/jobs/7": apiError(404, "not_found", "job 7 does not exist"),
  });
  document.querySelector('.folder__actions [aria-label^="Index Lectures"]').click();
  await settle();
  await clock.step();
  assert(text("job-body").includes("probably because it was restarted"), text("job-body"));
  eq(clock.pending, 0);
});

// --- server availability -------------------------------------------------------------

test("an unreachable server shows a banner and reconnects on its own", async () => {
  await mountIndex();
  const fake = fakeFetch({ "GET /api/health": [{ network: true }, json(200, { status: "ok", version: "0.1.0" })], "GET /api/collections": json(200, [LIB]) });
  const clock = manualScheduler();
  const app = startApp({ fetchImpl: fake.fetchImpl, schedule: clock.schedule, win: fakeWindow() });
  await app.ready;
  await settle();
  assert(!$("server-banner").hidden, "banner shown");
  eq($("server-banner").getAttribute("role"), "alert");
  eq(text("server-status"), "Server offline");
  eq(document.getElementById("server-status").dataset.state, "offline");
  eq(text("search-status"), ""); // not "Loading folders…" while offline
  eq(clock.delays, [HEALTH_RETRY_MS]);
  eq(fake.callsTo("GET /api/collections").length, 0);
  await clock.step();
  assert($("server-banner").hidden, "banner gone");
  eq(text("server-status"), "Connected");
  eq($("collection-select").value, "1");
});

test("a search during an outage says the server can't be reached", async () => {
  await boot({ "GET /api/search": { network: true } });
  await submitSearch("dijkstra");
  eq(text("search-status"), "Can't reach the SlideFind server");
  assert(!$("server-banner").hidden, "banner shown");
});
