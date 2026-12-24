// Small DOM helpers. All text goes in through text nodes and `textContent`;
// nothing in the UI parses HTML, so document text that contains markup is
// shown as written.

/**
 * Create an element. `props` sets properties (className, hidden, value, ...),
 * except `attrs` (attributes), `dataset` and `on` (event listeners).
 * Children may be nodes, strings (as text), or null/false (skipped).
 */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  const { attrs, dataset, on, ...rest } = props;
  for (const [key, value] of Object.entries(rest)) {
    if (value !== undefined) node[key] = value;
  }
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== undefined && value !== null && value !== false) {
      node.setAttribute(key, value === true ? "" : String(value));
    }
  }
  for (const [key, value] of Object.entries(dataset || {})) {
    node.setAttribute(`data-${key}`, String(value));
  }
  for (const [type, handler] of Object.entries(on || {})) {
    node.addEventListener(type, handler);
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
}

/** Replace all children of `node`. */
export function setChildren(node, ...children) {
  while (node.firstChild) node.removeChild(node.firstChild);
  append(node, children);
  return node;
}

/**
 * Split `text` into plain and highlighted segments. `highlights` are
 * [start, end) offsets in Unicode code points (as the API sends them), so
 * emoji and other astral characters count once. Ranges outside the text,
 * empty, reversed or overlapping an earlier range are ignored.
 */
export function highlightSegments(text, highlights) {
  const chars = Array.from(text);
  const ranges = (Array.isArray(highlights) ? highlights : [])
    .filter((r) => Array.isArray(r) && Number.isInteger(r[0]) && Number.isInteger(r[1]))
    .map(([start, end]) => [Math.max(0, start), Math.min(chars.length, end)])
    .filter(([start, end]) => start < end)
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);

  const segments = [];
  let cursor = 0;
  for (const [start, end] of ranges) {
    if (start < cursor) continue; // overlaps the previous highlight
    if (start > cursor) segments.push({ text: chars.slice(cursor, start).join(""), marked: false });
    segments.push({ text: chars.slice(start, end).join(""), marked: true });
    cursor = end;
  }
  if (cursor < chars.length) segments.push({ text: chars.slice(cursor).join(""), marked: false });
  return segments;
}

/** A fragment with `<mark>` around each highlighted range. */
export function highlighted(text, highlights) {
  const fragment = document.createDocumentFragment();
  for (const segment of highlightSegments(text, highlights)) {
    fragment.appendChild(
      segment.marked ? el("mark", {}, segment.text) : document.createTextNode(segment.text),
    );
  }
  return fragment;
}

export function formatScore(score) {
  return Number.isFinite(score) ? score.toFixed(4) : "–";
}

export function plural(count, one, many) {
  return `${count.toLocaleString("en-US")} ${count === 1 ? one : many}`;
}
