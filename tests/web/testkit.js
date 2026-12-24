// A tiny in-browser test runner and fakes for the web UI tests.
// Results are POSTed to /__report, a route that only the pytest harness adds.

const registered = [];

export function test(name, fn) {
  registered.push({ name, fn });
}

export class AssertionFailed extends Error {}

export function assert(condition, message = "assertion failed") {
  if (!condition) throw new AssertionFailed(message);
}

function stable(value) {
  return JSON.stringify(value, (key, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : v,
  );
}

export function eq(actual, expected, message = "") {
  const a = stable(actual);
  const e = stable(expected);
  if (a !== e) throw new AssertionFailed(`${message ? `${message}: ` : ""}expected ${e}, got ${a}`);
}

export async function rejects(promise, check) {
  try {
    await promise;
  } catch (error) {
    check(error);
    return;
  }
  throw new AssertionFailed("expected the promise to reject");
}

export async function runAll() {
  const results = [];
  for (const { name, fn } of registered) {
    try {
      await fn();
      results.push({ name, ok: true });
    } catch (error) {
      results.push({ name, ok: false, error: String((error && error.stack) || error) });
    }
  }
  return results;
}

export async function report(payload) {
  await fetch("/__report", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

/** Wait for pending promise chains and zero-delay timers to settle. */
export async function settle(rounds = 5) {
  for (let i = 0; i < rounds; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Poll `check` until it returns a truthy value (real time). */
export async function waitFor(check, { timeout = 20000, interval = 50, what = "condition" } = {}) {
  const deadline = Date.now() + timeout;
  for (;;) {
    let value;
    try {
      value = check();
    } catch {
      value = undefined;
    }
    if (value) return value;
    if (Date.now() > deadline) throw new AssertionFailed(`timed out waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
}

export function json(status, body) {
  return { status, body, contentType: "application/json" };
}

export function apiError(status, code, message) {
  return json(status, { error: { code, message } });
}

/**
 * A fake `fetch`. `routes` maps "METHOD /path" (path without query string)
 * to a reply, an array of replies used in turn (the last one repeats), or a
 * function (request) => reply. A reply is {status, body, contentType}, or
 * {network: true} to simulate an unreachable server, or a Promise of either.
 * Every request is recorded in `calls`.
 */
export function fakeFetch(routes = {}) {
  const calls = [];
  const counters = new Map();
  const handlers = { ...routes };

  async function fetchImpl(input, init = {}) {
    const url = new URL(String(input), "http://127.0.0.1");
    const method = (init.method || "GET").toUpperCase();
    const key = `${method} ${url.pathname}`;
    const call = {
      method,
      path: url.pathname,
      params: Object.fromEntries(url.searchParams),
      search: url.search,
      body: init.body === undefined ? undefined : JSON.parse(init.body),
      headers: init.headers || {},
    };
    calls.push(call);
    let handler = handlers[key];
    if (handler === undefined) return new Response("no fake route " + key, { status: 599 });
    if (Array.isArray(handler)) {
      const n = counters.get(key) || 0;
      counters.set(key, n + 1);
      handler = handler[Math.min(n, handler.length - 1)];
    }
    let reply = typeof handler === "function" ? handler(call) : handler;
    reply = await reply;
    if (init.signal && init.signal.aborted) {
      throw new DOMException("aborted", "AbortError");
    }
    if (reply.network) throw new TypeError("Failed to fetch");
    const body = typeof reply.body === "string" ? reply.body : JSON.stringify(reply.body);
    return new Response(reply.status === 204 ? null : body, {
      status: reply.status,
      headers: { "content-type": reply.contentType || "text/plain" },
    });
  }

  return {
    fetchImpl,
    calls,
    on(key, handler) {
      handlers[key] = handler;
      counters.delete(key);
    },
    callsTo(key) {
      return calls.filter((c) => `${c.method} ${c.path}` === key);
    },
  };
}

/** A scheduler the test advances by hand; `delays` records every requested delay. */
export function manualScheduler() {
  const queue = [];
  const delays = [];
  return {
    schedule(fn, ms) {
      queue.push(fn);
      delays.push(ms);
      return queue.length;
    },
    get pending() {
      return queue.length;
    },
    delays,
    /** Run the queued callbacks that exist now, in order, and let them settle. */
    async step() {
      const due = queue.splice(0, queue.length);
      for (const fn of due) await fn();
      await settle();
    },
  };
}

/** A minimal stand-in for `window` location/history/hashchange. */
export function fakeWindow(hash = "") {
  const listeners = [];
  const win = {
    location: { hash },
    replaced: [],
    history: {
      replaceState(_state, _title, url) {
        win.location.hash = url;
        win.replaced.push(url);
      },
    },
    addEventListener(type, fn) {
      if (type === "hashchange") listeners.push(fn);
    },
    navigate(next) {
      win.location.hash = next;
      for (const fn of listeners) fn();
    },
  };
  return win;
}

let markup = null;

/** Replace the page body with a fresh copy of index.html's body. */
export async function mountIndex() {
  if (markup === null) {
    const text = await (await fetch("/index.html")).text();
    markup = new DOMParser().parseFromString(text, "text/html");
  }
  while (document.body.firstChild) document.body.removeChild(document.body.firstChild);
  for (const child of markup.body.childNodes) document.body.appendChild(document.importNode(child, true));
  return document;
}
