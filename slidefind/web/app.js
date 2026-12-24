// Application start-up: wires the API client, shared state, views, the URL
// hash and the server-connection indicator together.

import { createApi } from "./client.js";
import { createCollections } from "./collections.js";
import { createJobMonitor } from "./jobs.js";
import { formatHash, parseHash } from "./router.js";
import { createSearch } from "./search.js";
import { createStore, folderName } from "./store.js";

export const HEALTH_RETRY_MS = 5000;

const $ = (id) => document.getElementById(id);

/**
 * Start the UI on the current document. Options are injectable for tests:
 * `fetchImpl`, `schedule(fn, ms)` and `location`/`history`-like `win`.
 */
export function startApp({
  fetchImpl,
  schedule = (fn, ms) => setTimeout(fn, ms),
  win = window,
} = {}) {
  const api = createApi(fetchImpl);
  const initial = parseHash(win.location.hash);
  const store = createStore({ selectedId: initial.collectionId });
  let view = initial.view;
  let healthTimer = null;

  // --- server status -----------------------------------------------------------
  const statusNode = $("server-status");
  const statusText = statusNode.querySelector(".server-status__text");
  const banner = $("server-banner");

  function setServer(state) {
    if (store.get().server === state) return;
    store.set({ server: state });
  }

  store.subscribe((state, previous) => {
    if (state.server === previous.server) return;
    statusNode.dataset.state = state.server;
    statusText.textContent =
      state.server === "online" ? "Connected" : state.server === "offline" ? "Server offline" : "Connecting…";
    banner.hidden = state.server !== "offline";
    if (state.server === "offline" && previous.server === "online") checkHealthSoon();
  });

  async function checkHealth() {
    healthTimer = null;
    try {
      await api.health();
      const wasOffline = store.get().server !== "online";
      setServer("online");
      if (wasOffline) await collections.load();
    } catch {
      setServer("offline");
      checkHealthSoon();
    }
  }

  function checkHealthSoon() {
    if (healthTimer === null) healthTimer = schedule(checkHealth, HEALTH_RETRY_MS);
  }

  const onNetworkError = () => {
    setServer("offline");
    checkHealthSoon();
  };

  $("server-retry").addEventListener("click", () => checkHealth());

  // --- views ---------------------------------------------------------------------
  const search = createSearch({
    api,
    store,
    onNetworkError,
    elements: {
      form: $("search-form"),
      query: $("query"),
      type: $("filter-type"),
      name: $("filter-name"),
      limit: $("filter-limit"),
      clear: $("search-clear"),
      status: $("search-status"),
      results: $("search-results"),
      pager: $("search-pager"),
      prev: $("page-prev"),
      next: $("page-next"),
      pageLabel: $("page-label"),
    },
  });

  const jobs = createJobMonitor({
    api,
    store,
    schedule,
    body: $("job-body"),
    onNetworkError,
    onNetworkRestored: () => setServer("online"),
    onFinished: (report, collection) => {
      if (report.state === "completed" && store.get().selectedId === collection.id) search.refresh();
    },
  });

  const collections = createCollections({
    api,
    store,
    jobs,
    onNetworkError,
    elements: {
      picker: $("collection-select"),
      list: $("collection-list"),
      status: $("collections-status"),
      form: $("add-folder-form"),
      input: $("folder-path"),
      error: $("folder-error"),
      indexAfterAdd: $("index-after-add"),
      submit: $("add-folder-submit"),
    },
  });

  function showView(name) {
    view = name;
    for (const section of document.querySelectorAll("[data-view]")) {
      section.hidden = section.dataset.view !== name;
    }
    for (const link of document.querySelectorAll("[data-view-link]")) {
      if (link.dataset.viewLink === name) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    const selected = store.get().selectedId;
    const where = selected ? store.get().collections.find((c) => c.id === selected) : null;
    document.title = `${name === "library" ? "Library" : "Search"}${where ? ` · ${folderName(where.root)}` : ""} · SlideFind`;
  }

  function syncHash() {
    const hash = formatHash({ view, collectionId: store.get().selectedId });
    if (win.location.hash !== hash) win.history.replaceState(null, "", hash);
  }

  // Keep the selected folder in every navigation link.
  function updateLinks() {
    const id = store.get().selectedId;
    for (const link of document.querySelectorAll("[data-view-link], .brand")) {
      const target = link.dataset.viewLink || "search";
      link.setAttribute("href", formatHash({ view: target, collectionId: id }));
    }
  }

  store.subscribe((state, previous) => {
    if (state.selectedId !== previous.selectedId || state.collections !== previous.collections) {
      updateLinks();
      syncHash();
      showView(view);
    }
  });

  win.addEventListener("hashchange", () => {
    const next = parseHash(win.location.hash);
    if (next.collectionId && next.collectionId !== store.get().selectedId) {
      const known = store.get().collections.some((c) => c.id === next.collectionId);
      if (known) store.set({ selectedId: next.collectionId });
    }
    showView(next.view);
    syncHash();
    if (next.view === "search") $("query").focus();
  });

  showView(view);
  updateLinks();
  const ready = checkHealth();
  return { store, api, search, jobs, collections, ready, showView };
}

if (typeof window !== "undefined" && !window.__SLIDEFIND_NO_AUTOSTART__) {
  window.addEventListener("DOMContentLoaded", () => startApp());
}
