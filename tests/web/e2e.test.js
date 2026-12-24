// End to end in a real browser: the real UI, the real B7 API and B5/B6 behind
// it, on a temporary database and a temporary copy of the test fixtures.
// The pytest harness passes the folder path as ?root=...

import { startApp } from "/app.js";
import { assert, eq, fakeWindow, mountIndex, test, waitFor } from "./testkit.js";

const root = new URLSearchParams(location.search).get("root");
const $ = (id) => document.getElementById(id);
const text = (id) => $(id).textContent.replace(/\s+/g, " ").trim();
const cards = () => Array.from(document.querySelectorAll("#search-results .result"));

async function search(query) {
  const before = $("search-status").textContent;
  $("query").value = query;
  $("search-submit").click();
  await waitFor(() => $("search-results").getAttribute("aria-busy") === "false" && $("search-status").textContent !== before && $("search-status").textContent !== "Searching…", { what: `results for ${query}` });
}

test("register, index and search the fixtures through the UI", async () => {
  assert(root, "the harness passes ?root=");
  await mountIndex();
  const app = startApp({ win: fakeWindow() });
  await app.ready;
  await waitFor(() => text("server-status") === "Connected", { what: "connection" });
  eq($("collection-select").options[0].textContent, "No folders yet");

  // Register the folder; indexing starts on its own.
  $("folder-path").value = root;
  $("add-folder-submit").click();
  await waitFor(() => text("job-body").startsWith("Completed"), { what: "indexing to complete", timeout: 60000 });
  assert(text("job-body").startsWith("Completed with 1 problem"), text("job-body"));
  const counts = Object.fromEntries(Array.from(document.querySelectorAll("#job-body .counts tr")).map((r) => [r.cells[0].textContent, r.cells[1].textContent]));
  eq(counts["Supported files found"], "4");
  eq(counts["Read and indexed"], "2");
  eq(counts["Linked to identical indexed content"], "1");
  eq(counts["Could not be indexed"], "1");
  assert(text("job-body").includes("corrupt.pdf"), "the corrupt file is reported");
  eq($("collection-select").value, "1");
  assert(document.querySelector(".folder--selected .folder__path").textContent.length > 0);

  // A technical term: one PDF page, with the term highlighted.
  await search("C++");
  eq(text("search-status"), `1 page or slide matches “C++” in ${document.querySelector("#collection-select option:checked").textContent}`);
  let [card] = cards();
  eq(card.querySelector(".badge").textContent, "PDFPage 1");
  eq(card.querySelector(".result__file").textContent, "sample-duplicate.pdf");
  eq(Array.from(card.querySelectorAll("mark")).map((m) => m.textContent), ["C++"]);
  eq(card.querySelector(".result__source").textContent, "Matched in page text");
  eq(card.querySelector(".result__paths").textContent, "Identical copy at: sample.pdf");
  eq(card.querySelector(".result__score").textContent, "score 0.4254");
  eq(Array.from(card.querySelectorAll(".explain__table tbody tr th")).map((c) => c.textContent), ["c++"]);

  // The PDF link serves the real file.
  const pdfHref = card.querySelector(".result__actions a").getAttribute("href");
  eq(pdfHref, "/api/documents/1/file#page=1");
  const pdf = await fetch(pdfHref.split("#")[0]);
  eq([pdf.status, pdf.headers.get("content-type")], [200, "application/pdf"]);

  // A phrase that is only in the speaker notes of slide 1.
  await search('"priority queue"');
  [card] = cards();
  eq(cards().length, 1);
  eq(card.querySelector(".badge").textContent, "PPTXSlide 1");
  eq(card.querySelector(".result__title").textContent, "Graph Search");
  eq(Array.from(card.querySelectorAll("mark")).map((m) => m.textContent), ["priority queue"]);
  eq(card.querySelector(".result__source").textContent, "Matched in speaker notes");
  eq(card.querySelector(".result__score").textContent, "score 0.3664");

  // The slide's full text comes from the units endpoint.
  card.querySelector(".result__actions button").click();
  await waitFor(() => card.querySelector(".unit-text__body"), { what: "slide text" });
  assert(card.querySelector(".unit-text__body").textContent.startsWith("Graph Search\n\nBreadth-first search"), "slide text");

  // Bare terms are ranked: the slide title outranks the PDF body.
  await search("dijkstra");
  eq(cards().map((c) => c.querySelector(".badge").textContent), ["PPTXSlide 1", "PDFPage 1"]);
  $("filter-type").value = "pdf";
  $("filter-type").dispatchEvent(new Event("change"));
  await waitFor(() => cards().length === 1 && cards()[0].querySelector(".badge").textContent === "PDFPage 1", { what: "PDF filter" });

  // Wrong word order: no phrase match, a designed empty state.
  $("filter-type").value = "";
  await search('"search graph"');
  eq(cards().length, 0);
  assert(text("search-results").includes("No matches"), text("search-results"));

  // A query the server refuses is explained.
  await search("x".repeat(501));
  eq(text("search-status"), "That query is too long");

  // Registering the same folder again shows the server's reason.
  $("folder-path").value = root;
  $("add-folder-submit").click();
  await waitFor(() => text("folder-error"), { what: "duplicate folder error" });
  eq(text("folder-error"), "That folder is already in the library: this folder is already collection 1");
});
