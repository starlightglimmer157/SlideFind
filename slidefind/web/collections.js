// Folders (collections): the header picker, the Library list and the
// "Add a folder" form. A collection has only an id and a root path.

import { el, plural, setChildren } from "./dom.js";
import { folderName, selectedCollection } from "./store.js";

const ROOT_ERRORS = {
  invalid_root: "That folder can't be used",
  already_registered: "That folder is already in the library",
  invalid_request: "That path was not accepted",
};

/** A client-side check before sending; the server checks everything again. */
export function validateRoot(value) {
  if (!value.trim()) return "Enter the full path of a folder.";
  if (value.length > 4096) return "That path is too long.";
  return "";
}

export function createCollections({
  api,
  store,
  elements,
  jobs,
  onSelect = () => {},
  onNetworkError = () => {},
}) {
  const { picker, list, status, form, input, error, indexAfterAdd, submit } = elements;

  async function load() {
    try {
      const collections = await api.listCollections();
      const state = store.get();
      const stillThere = collections.some((c) => c.id === state.selectedId);
      const selectedId = stillThere ? state.selectedId : collections.length ? collections[0].id : null;
      store.set({ collections, collectionsLoaded: true, selectedId });
      return collections;
    } catch (failure) {
      if (failure.code === "network_error") onNetworkError(failure);
      status.textContent = `Couldn't load folders: ${failure.message}`;
      return null;
    }
  }

  function renderPicker(state) {
    const options = state.collections.map((c) =>
      el("option", { value: String(c.id), selected: c.id === state.selectedId, title: c.root }, folderName(c.root)),
    );
    if (options.length === 0) {
      options.push(el("option", { value: "" }, state.collectionsLoaded ? "No folders yet" : "Loading…"));
    }
    setChildren(picker, options);
    picker.disabled = state.collections.length === 0;
  }

  function renderList(state) {
    if (!state.collectionsLoaded) return;
    if (state.collections.length === 0) {
      status.textContent = "";
      setChildren(list, el("li", { className: "folder-list__empty" }, "No folders yet. Add one above to start."));
      return;
    }
    status.textContent = plural(state.collections.length, "folder", "folders");
    setChildren(
      list,
      state.collections.map((collection) => {
        const selected = collection.id === state.selectedId;
        return el(
          "li",
          { className: `folder${selected ? " folder--selected" : ""}` },
          el(
            "div",
            { className: "folder__info" },
            el("p", { className: "folder__name" }, folderName(collection.root), selected ? el("span", { className: "tag" }, "Selected") : null),
            el("p", { className: "folder__path" }, collection.root),
          ),
          el(
            "div",
            { className: "folder__actions" },
            selected
              ? null
              : el("button", {
                  type: "button",
                  className: "button button--small",
                  textContent: "Select",
                  attrs: { "aria-label": `Select ${folderName(collection.root)}` },
                  on: { click: () => select(collection.id) },
                }),
            el("button", {
              type: "button",
              className: "button button--small button--primary",
              textContent: "Index",
              disabled: state.jobRunning,
              attrs: { "aria-label": `Index ${folderName(collection.root)} (changed files only)` },
              on: { click: () => startIndexing(collection, false) },
            }),
            el("button", {
              type: "button",
              className: "button button--small",
              textContent: "Full re-index",
              disabled: state.jobRunning,
              attrs: { "aria-label": `Re-read every file in ${folderName(collection.root)}` },
              on: { click: () => startIndexing(collection, true) },
            }),
          ),
        );
      }),
    );
  }

  function select(id) {
    if (store.get().selectedId === id) return;
    store.set({ selectedId: id });
    onSelect(id);
  }

  async function startIndexing(collection, full) {
    if (store.get().selectedId !== collection.id) select(collection.id);
    await jobs.start(collection, { full });
  }

  function showError(message) {
    error.textContent = message;
    input.setAttribute("aria-invalid", message ? "true" : "false");
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const root = input.value;
    const problem = validateRoot(root);
    if (problem) {
      showError(problem);
      input.focus();
      return;
    }
    showError("");
    submit.disabled = true;
    submit.textContent = "Adding…";
    try {
      const collection = await api.createCollection(root);
      input.value = "";
      await load();
      select(collection.id);
      status.textContent = `Added ${folderName(collection.root)}.`;
      if (indexAfterAdd.checked) {
        const fresh = store.get().collections.find((c) => c.id === collection.id) || collection;
        await jobs.start(fresh, { full: false });
      }
    } catch (failure) {
      if (failure.code === "network_error") onNetworkError(failure);
      const heading = ROOT_ERRORS[failure.code];
      showError(heading ? `${heading}: ${failure.message}` : failure.message);
      input.focus();
    } finally {
      submit.disabled = false;
      submit.textContent = "Add folder";
    }
  });

  picker.addEventListener("change", () => {
    const id = Number(picker.value);
    if (id) select(id);
  });

  store.subscribe((state, previous) => {
    if (
      state.collections !== previous.collections ||
      state.selectedId !== previous.selectedId ||
      state.collectionsLoaded !== previous.collectionsLoaded
    ) {
      renderPicker(state);
      renderList(state);
    } else if (state.jobRunning !== previous.jobRunning) {
      renderList(state);
    }
  });

  return { load, select, selected: () => selectedCollection(store.get()) };
}
