// API client for the SlideFind backend (B7). Every request goes through
// `request`, which turns every failure into an ApiError with a stable `code`:
// the server's own error code, "network_error" when the server cannot be
// reached, or "bad_response" when the answer is not the expected JSON.

export const API_BASE = "/api";

// Route templates, exactly as in the backend's OpenAPI document
// (tests/integration/test_web_ui.py checks them against it).
export const ROUTES = Object.freeze({
  health: "/health",
  collections: "/collections",
  collection: "/collections/{collection_id}",
  startIndexing: "/collections/{collection_id}/index",
  job: "/jobs/{job_id}",
  jobReport: "/jobs/{job_id}/report",
  search: "/search",
  document: "/documents/{document_id}",
  unit: "/documents/{document_id}/units/{unit_number}",
  file: "/documents/{document_id}/file",
});

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = "ApiError";
    this.status = status; // 0 when no HTTP response arrived
    this.code = code;
  }

  get isNetworkError() {
    return this.code === "network_error";
  }
}

/** Fill `{name}` placeholders in a route template, URL-encoding each value. */
export function buildPath(template, params = {}) {
  return API_BASE + template.replace(/\{(\w+)\}/g, (_, name) => {
    if (!(name in params)) throw new Error(`missing route parameter: ${name}`);
    return encodeURIComponent(String(params[name]));
  });
}

/**
 * Query string for GET /api/search. The query text is sent exactly as typed;
 * optional filters are left out when empty.
 */
export function searchParams({ collectionId, q, type, name, limit, offset }) {
  const params = new URLSearchParams();
  params.set("collection_id", String(collectionId));
  params.set("q", q);
  if (type) params.set("type", type);
  if (name) params.set("name", name);
  if (limit !== undefined && limit !== null) params.set("limit", String(limit));
  if (offset) params.set("offset", String(offset));
  return params;
}

async function readJson(response) {
  const type = response.headers.get("content-type") || "";
  if (!type.includes("application/json")) return undefined;
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

/**
 * Create an API client. `fetchImpl` is injectable for tests.
 */
export function createApi(fetchImpl = (...args) => globalThis.fetch(...args)) {
  async function request(method, template, { params, query, body, signal } = {}) {
    let url = buildPath(template, params);
    if (query) url += `?${query.toString()}`;
    const init = { method, headers: { Accept: "application/json" }, signal };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetchImpl(url, init);
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      throw new ApiError(0, "network_error", "Can't reach the SlideFind server.");
    }

    const data = await readJson(response);
    if (response.ok) {
      if (data === undefined) {
        throw new ApiError(response.status, "bad_response", "The server sent an unexpected answer.");
      }
      return data;
    }
    const error = data && data.error;
    if (error && typeof error.code === "string" && typeof error.message === "string") {
      throw new ApiError(response.status, error.code, error.message);
    }
    throw new ApiError(
      response.status,
      "bad_response",
      `The server answered with HTTP ${response.status}.`,
    );
  }

  return {
    health: (options) => request("GET", ROUTES.health, options),
    listCollections: (options) => request("GET", ROUTES.collections, options),
    createCollection: (root, options = {}) =>
      request("POST", ROUTES.collections, { ...options, body: { root } }),
    getCollection: (collectionId, options = {}) =>
      request("GET", ROUTES.collection, { ...options, params: { collection_id: collectionId } }),
    startIndexing: (collectionId, { full = false, ...options } = {}) =>
      request("POST", ROUTES.startIndexing, {
        ...options,
        params: { collection_id: collectionId },
        query: full ? new URLSearchParams({ full: "true" }) : undefined,
      }),
    getJob: (jobId, options = {}) =>
      request("GET", ROUTES.job, { ...options, params: { job_id: jobId } }),
    getJobReport: (jobId, options = {}) =>
      request("GET", ROUTES.jobReport, { ...options, params: { job_id: jobId } }),
    search: (criteria, options = {}) =>
      request("GET", ROUTES.search, { ...options, query: searchParams(criteria) }),
    getUnit: (documentId, unitNumber, options = {}) =>
      request("GET", ROUTES.unit, {
        ...options,
        params: { document_id: documentId, unit_number: unitNumber },
      }),
  };
}

/** Link to a document's source file; PDFs open at `page` where viewers support it. */
export function fileUrl(documentId, page) {
  const url = buildPath(ROUTES.file, { document_id: documentId });
  return page ? `${url}#page=${page}` : url;
}
