// Rendering of one search result: a single PDF page or PowerPoint slide.
// Only fields the API returns are shown; all text goes in as text nodes.

import { fileUrl } from "./client.js";
import { el, formatScore, highlighted, setChildren } from "./dom.js";

const FIELD_LABELS = { title: "slide title", body: "page text", notes: "speaker notes" };

/** "Page 3" or "Slide 12". */
export function unitLabel(result) {
  return `${result.unit_kind === "slide" ? "Slide" : "Page"} ${result.unit_number}`;
}

/** Where the snippet came from, in words, or "" if the API sent no field. */
export function snippetSource(result) {
  const field = result.snippet && result.snippet.field;
  if (!field) return "";
  if (field === "body") return result.unit_kind === "slide" ? "slide text" : "page text";
  return FIELD_LABELS[field] || field;
}

function typeBadge(result) {
  const isSlide = result.file_type === "pptx";
  return el(
    "span",
    { className: `badge ${isSlide ? "badge--slide" : "badge--page"}` },
    el("span", { className: "badge__type" }, isSlide ? "PPTX" : "PDF"),
    el("span", { className: "badge__unit" }, unitLabel(result)),
  );
}

function explanation(result) {
  const terms = Array.isArray(result.explanation) ? result.explanation : [];
  if (terms.length === 0) return null;
  const rows = terms.map((t) =>
    el(
      "tr",
      {},
      el("th", { attrs: { scope: "row" } }, el("code", {}, t.term)),
      el("td", {}, formatScore(t.idf)),
      el("td", {}, formatScore(t.weighted_tf)),
      el("td", {}, formatScore(t.score)),
    ),
  );
  return el(
    "details",
    { className: "explain" },
    el("summary", {}, "Why this result"),
    el(
      "table",
      { className: "explain__table" },
      el(
        "caption",
        {},
        "The score is the sum of each matched term's score (BM25F). Words are shown in their indexed (stemmed) form.",
      ),
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", { attrs: { scope: "col" } }, "Term"),
          el("th", { attrs: { scope: "col", title: "Inverse document frequency: rarer terms count more" } }, "IDF"),
          el("th", { attrs: { scope: "col", title: "Field-weighted term frequency" } }, "Weighted TF"),
          el("th", { attrs: { scope: "col" } }, "Score"),
        ),
      ),
      el("tbody", {}, rows),
      el(
        "tfoot",
        {},
        el(
          "tr",
          {},
          el("th", { attrs: { scope: "row", colspan: 3 } }, "Total"),
          el("td", {}, formatScore(result.score)),
        ),
      ),
    ),
  );
}

function unitTextToggle(result, api) {
  const label = result.unit_kind === "slide" ? "slide" : "page";
  const panelId = `unit-text-${result.document_id}-${result.unit_number}`;
  const panel = el("div", { className: "unit-text", id: panelId, hidden: true });
  let loaded = false;
  const button = el("button", {
    type: "button",
    className: "button button--small",
    textContent: `Show ${label} text`,
    attrs: { "aria-expanded": "false", "aria-controls": panelId },
  });
  button.addEventListener("click", async () => {
    const open = button.getAttribute("aria-expanded") === "true";
    if (open) {
      panel.hidden = true;
      button.setAttribute("aria-expanded", "false");
      button.textContent = `Show ${label} text`;
      return;
    }
    panel.hidden = false;
    button.setAttribute("aria-expanded", "true");
    button.textContent = `Hide ${label} text`;
    if (loaded) return;
    setChildren(panel, el("p", { className: "muted" }, "Loading…"));
    try {
      const unit = await api.getUnit(result.document_id, result.unit_number);
      loaded = true;
      setChildren(
        panel,
        unit.text
          ? el("pre", { className: "unit-text__body" }, unit.text)
          : el("p", { className: "muted" }, `This ${label} has no text.`),
      );
    } catch (error) {
      setChildren(panel, el("p", { className: "inline-error" }, error.message));
    }
  });
  return { button, panel };
}

/** One result as an `<li>` containing an `<article>`. */
export function renderResult(result, { api }) {
  const isSlide = result.file_type === "pptx";
  // The unit's own title (slide title) first, then the document's title, then the file.
  const headingText = result.section || result.document_title || result.document_name;
  const showDocTitle =
    result.document_title && headingText !== result.document_title && result.document_title !== result.document_name;
  const source = snippetSource(result);
  const snippet = result.snippet || { text: "", highlights: [] };
  const otherPaths = (result.paths || []).slice(1);
  const { button: textButton, panel: textPanel } = unitTextToggle(result, api);

  const fileLink = isSlide
    ? el("a", { className: "button button--small", href: fileUrl(result.document_id), attrs: { download: "" } }, "Download .pptx")
    : el(
        "a",
        {
          className: "button button--small",
          href: fileUrl(result.document_id, result.unit_number),
          target: "_blank",
          rel: "noopener",
        },
        `Open PDF at page ${result.unit_number}`,
      );

  return el(
    "li",
    { className: "result" },
    el(
      "article",
      { attrs: { "aria-label": `${result.document_name}, ${unitLabel(result)}` } },
      el(
        "header",
        { className: "result__header" },
        typeBadge(result),
        el("h3", { className: "result__title" }, headingText),
        el("p", { className: "result__score", attrs: { title: "Relevance score" } }, `score ${formatScore(result.score)}`),
      ),
      el(
        "p",
        { className: "result__document" },
        el("span", { className: "result__file" }, result.paths && result.paths[0] ? result.paths[0] : result.document_name),
        showDocTitle ? el("span", { className: "result__doc-title" }, ` · ${result.document_title}`) : null,
      ),
      snippet.text
        ? el("blockquote", { className: "result__snippet" }, highlighted(snippet.text, snippet.highlights))
        : el("p", { className: "result__snippet result__snippet--empty muted" }, "No text to preview."),
      source ? el("p", { className: "result__source" }, `Matched in ${source}`) : null,
      otherPaths.length
        ? el("p", { className: "result__paths" }, `Identical copy at: ${otherPaths.join(", ")}`)
        : null,
      el("div", { className: "result__actions" }, fileLink, textButton),
      textPanel,
      explanation(result),
    ),
  );
}
