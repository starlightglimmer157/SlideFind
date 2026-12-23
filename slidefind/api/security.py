"""Request checks against other web sites (SPEC, "Security").

The server binds to 127.0.0.1 and has no authentication, so the browser is
the attack surface. Two checks run before routing:

1. **Host header.** A page that reaches the API through DNS rebinding sends
   its own host name. Only ``127.0.0.1`` and ``localhost`` (any port) are
   accepted.
2. **Cross-site writes.** A page on another site can still send requests to
   ``http://127.0.0.1:<port>`` directly, and the browser then sends a valid
   Host header. Browsers do not let it read the answers (no CORS headers are
   ever sent), but a POST would still take effect. So POST, PUT, PATCH and
   DELETE are refused when the browser says they come from another origin:
   an ``Origin`` header that is not this server, or ``Sec-Fetch-Site`` other
   than ``same-origin`` or ``none``. Clients that send neither (curl,
   scripts) are local programs and are allowed.

GET requests only read, and their responses cannot be read cross-origin.
"""

from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send

from .errors import error_response

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SAME_ORIGIN_FETCH_SITES = frozenset({"same-origin", "none"})


def host_name(header: str) -> str:
    """The host part of a Host header value, lower-cased, without the port.

    ``[::1]:8000`` gives ``::1``; ``localhost:8000`` gives ``localhost``.
    """
    value = header.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end > 0 else ""
    return value.split(":", 1)[0]


def is_cross_site(method: str, host: str, origin: str | None, fetch_site: str | None) -> bool:
    """True if a state-changing request comes from a page of another origin.

    ``host`` is the request's Host header; the only accepted Origin is
    ``http://`` plus that same host and port.
    """
    if method.upper() not in UNSAFE_METHODS:
        return False
    if origin is not None:
        return origin.strip().lower() != f"http://{host.strip().lower()}"
    if fetch_site is not None:
        return fetch_site.strip().lower() not in SAME_ORIGIN_FETCH_SITES
    return False


class HostCheckMiddleware:
    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]) -> None:
        self.app = app
        self.allowed = frozenset(host.lower() for host in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in scope.get("headers") or []
            }
            host = headers.get("host", "")
            if host_name(host) not in self.allowed:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                response = error_response(
                    400, "invalid_host", "The Host header is not an allowed local host name."
                )
                await response(scope, receive, send)
                return
            if scope["type"] == "http" and is_cross_site(
                scope["method"], host, headers.get("origin"), headers.get("sec-fetch-site")
            ):
                response = error_response(
                    403, "cross_origin", "Requests from other web sites are not allowed."
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
