// Search view: form handling, request sequencing, paging and result states.
// The query is sent exactly as typed; ranking, phrases and snippets all come
// from the server.

import { el, plural, setChildren } from "./dom.js";
import { renderResult } from "./results.js";
import { folderName, selectedCollection } from "./store.js";

const SEARCH_TIPS = [
  ["dijkstra", "pages and slides that mention a word"],
  ['"priority queue"', "an exact phrase, in quotes"],
  ['graph "shortest path"', "a phrase, ranked by the other words"],
];

/**
 * Wire the search form. `elements` holds the DOM nodes from index.html.
 * Returns `{ run, refresh, reset, criteria }`.
 */
export function createSearch({ api, store, elements, onNetworkError = () => {} }) {
  const { form, query, type, name, limit, clear, status, results, pager, prev, next, pageLabel } =
    elements;
  let sequence = 0;
  let controller = null;
  let current = null; // the criteria of the last search sent

  function readForm(offset = 0) {
    return {
      q: query.value,
      type: type.value || undefined,
      name: name.value || undefined,
      limit: Number(limit.value) || 10,
      offset,
    };
  }

  function showIntro() {
    pager.hidden = true;
    results.setAttribute("aria-busy", "false");
    const collection = selectedCollection(store.get());
    if (!store.get().collectionsLoaded) {
      status.textContent = store.get().server === "offline" ? "" : "Loading folders…";
      setChildren(results);
      return;
    }
    if (!collection) {
      status.textContent = "";
      setChildren(
        results,
        el(
          "div",
          { className: "empty-state" },
          el("h2", {}, "Add a folder to search"),
          el("p", {}, "SlideFind searches inside the PDF and PowerPoint files of folders you add. Results point to the exact page or slide."),
          el("a", { className: "button button--primary", href: "#/library" }, "Go to Library"),
        ),
      );
      return;
    }
    status.textContent = "";
    setChildren(
      results,
      el(
        "div",
        { className: "empty-state" },
        el("h2", {}, `Search ${folderName(collection.root)}`),
        el("p", {}, "Every result is a single PDF page or PowerPoint slide, with the matching text highlighted."),
        el(
          "ul",
          { className: "tips" },
          SEARCH_TIPS.map(([example, meaning]) =>
            el(
              "li",
              {},
              el(
                "button",
                {
                  type: "button",
                  className: "tip",
                  on: {
                    click: () => {
                      query.value = example;
                      run();
                    },
                  },
                },
                el("code", {}, example),
              ),
              ` ${meaning}`,
            ),
          ),
        ),
      ),
    );
  }

  function showLoading() {
    results.setAttribute("aria-busy", "true");
    results.classList.add("results--loading");
    status.textContent = "Searching…";
  }

  function showError(error) {
    results.setAttribute("aria-busy", "false");
    results.classList.remove("results--loading");
    pager.hidden = true;
    let title = "Search failed";
    let detail = error.message;
    if (error.code === "network_error") {
      title = "Can't reach the SlideFind server";
      detail = "Check that slidefind serve is still running, then search again.";
    } else if (error.code === "query_too_long") {
      title = "That query is too long";
      detail = "Queries are limited to 500 characters.";
    } else if (error.code === "not_found") {
      title = "This folder is no longer available";
    }
    status.textContent = title;
    setChildren(
      results,
      el("div", { className: "empty-state empty-state--error", attrs: { role: "alert" } },
        el("h2", {}, title),
        el("p", {}, detail)),
    );
  }

  function showPage(page, criteria) {
    results.setAttribute("aria-busy", "false");
    results.classList.remove("results--loading");
    const collection = selectedCollection(store.get());
    const where = collection ? ` in ${folderName(collection.root)}` : "";
    if (page.total === 0 || page.results.length === 0) {
      pager.hidden = true;
      const beyond = page.total > 0;
      status.textContent = beyond
        ? `No more results (${plural(page.total, "result", "results")} in total).`
        : `No pages or slides match “${criteria.q}”${where}.`;
      setChildren(
        results,
        el(
          "div",
          { className: "empty-state" },
          el("h2", {}, beyond ? "No more results" : "No matches"),
          beyond
            ? null
            : el(
                "ul",
                { className: "hints" },
                el("li", {}, "Quoted phrases must appear word for word, in this order, in one title, body or notes field."),
                el("li", {}, "Very common words such as “the” are ignored outside quotes."),
                criteria.type || criteria.name
                  ? el("li", {}, "Filters are on: try removing the type or file-name filter.")
                  : null,
                el("li", {}, "Files added or changed since the last indexing run are not searchable until you index again."),
              ),
        ),
      );
      return;
    }

    const first = criteria.offset + 1;
    const last = criteria.offset + page.results.length;
    const range = page.total > page.results.length ? ` · showing ${first}–${last}` : "";
    const count = plural(page.total, "page or slide", "pages and slides");
    const verb = page.total === 1 ? "matches" : "match";
    status.textContent = `${count} ${verb} “${criteria.q}”${where}${range}`;
    setChildren(
      results,
      el("ol", { className: "result-list", attrs: { start: first } }, page.results.map((r) => renderResult(r, { api }))),
    );

    const hasPrev = criteria.offset > 0;
    const hasNext = last < page.total;
    pager.hidden = !(hasPrev || hasNext);
    prev.disabled = !hasPrev;
    next.disabled = !hasNext;
    const pages = Math.ceil(page.total / criteria.limit);
    pageLabel.textContent = `Page ${Math.floor(criteria.offset / criteria.limit) + 1} of ${pages}`;
  }

  /** Run a search with the form's values (or explicit criteria). */
  async function run(criteria = readForm()) {
    const collection = selectedCollection(store.get());
    if (!collection) {
      current = null;
      showIntro();
      return;
    }
    if (!criteria.q.trim()) {
      current = null;
      showIntro();
      status.textContent = "Type something to search for.";
      query.focus();
      return;
    }
    const mine = ++sequence;
    if (controller) controller.abort();
    controller = new AbortController();
    current = { ...criteria, collectionId: collection.id };
    showLoading();
    try {
      const page = await api.search(current, { signal: controller.signal });
      if (mine !== sequence) return; // a newer search has started
      showPage(page, current);
    } catch (error) {
      if (error.name === "AbortError" || mine !== sequence) return;
      if (error.code === "network_error") onNetworkError(error);
      showError(error);
    }
  }

  /** Run the last search again (same query, filters and page), if any. */
  function refresh() {
    if (current && selectedCollection(store.get())) return run({ ...current });
    showIntro();
    return Promise.resolve();
  }

  function reset() {
    sequence += 1;
    if (controller) controller.abort();
    current = null;
    form.reset();
    showIntro();
    query.focus();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run();
  });
  clear.addEventListener("click", reset);
  prev.addEventListener("click", () => {
    if (current) run({ ...current, offset: Math.max(0, current.offset - current.limit) });
  });
  next.addEventListener("click", () => {
    if (current) run({ ...current, offset: current.offset + current.limit });
  });
  for (const control of [type, limit]) {
    control.addEventListener("change", () => {
      if (current) run(readForm());
    });
  }

  store.subscribe((state, previous) => {
    if (state.selectedId !== previous.selectedId) {
      if (current) run(readForm());
      else showIntro();
    } else if (!current && (state.collectionsLoaded !== previous.collectionsLoaded ||
               (!state.collectionsLoaded && state.server !== previous.server))) {
      showIntro(); // folders arrived, or the server state changed while waiting for them
    }
  });

  showIntro();
  return { run, refresh, reset, criteria: () => current };
}
