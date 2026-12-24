// The URL hash holds the view and the selected folder, e.g.
// "#/search?collection=2", so reloading or sharing a link keeps both and the
// browser's back button moves between views. Nothing is kept in storage.

export const VIEWS = ["search", "library"];

export function parseHash(hash) {
  const raw = String(hash || "").replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  const view = VIEWS.includes(path) ? path : "search";
  const value = new URLSearchParams(query).get("collection");
  const id = value !== null && /^[1-9]\d*$/.test(value) ? Number(value) : null;
  return { view, collectionId: id };
}

export function formatHash({ view, collectionId }) {
  const target = VIEWS.includes(view) ? view : "search";
  return collectionId ? `#/${target}?collection=${collectionId}` : `#/${target}`;
}
