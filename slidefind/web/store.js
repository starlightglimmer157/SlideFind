// Shared UI state with change notification. Holds only what several parts
// of the page need: the folders (collections), the selected one, whether the
// server answers, and whether an indexing job is running.

export function createStore(initial = {}) {
  let state = {
    collections: [], // [{id, root}] as returned by GET /api/collections
    collectionsLoaded: false,
    selectedId: null, // id of the selected collection, or null
    server: "checking", // "checking" | "online" | "offline"
    jobRunning: false,
    ...initial,
  };
  const listeners = new Set();

  return {
    get: () => state,
    set(changes) {
      const previous = state;
      state = { ...state, ...changes };
      for (const listener of listeners) listener(state, previous);
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** The selected collection object, or null. */
export function selectedCollection(state) {
  return state.collections.find((c) => c.id === state.selectedId) || null;
}

/** The last part of a Windows or POSIX folder path ("C:\a\Lectures" -> "Lectures"). */
export function folderName(root) {
  const trimmed = String(root).replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  const last = parts[parts.length - 1];
  return last || String(root);
}
