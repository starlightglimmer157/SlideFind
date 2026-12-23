"""Application factory.

``create_app`` only builds the FastAPI object. The database is opened and
the job manager created when the application starts (its lifespan), so
importing this module or calling ``create_app`` touches no files.

Run with ``slidefind serve`` (see ``server.py``) or
``uvicorn --factory slidefind.api.app:create_app --host 127.0.0.1``.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from slidefind import __version__
from slidefind.analysis import TextAnalyzer
from slidefind.models import Analyzer
from slidefind.parsing import ParserRegistry, default_registry

from . import routes, web
from .config import Settings
from .dependencies import Services
from .errors import install_error_handlers
from .security import HostCheckMiddleware

DESCRIPTION = """\
Local, offline search over PDF pages and PowerPoint slides.

Register a folder, start an indexing job, poll it, then search. Errors are
`{"error": {"code": "...", "message": "..."}}` with a stable `code`.
Only requests whose Host header is `127.0.0.1` or `localhost` are accepted,
and no CORS headers are sent.
"""


def create_app(
    settings: Settings | None = None,
    *,
    registry_factory: Callable[[], ParserRegistry] = default_registry,
    analyzer_factory: Callable[[], Analyzer] = TextAnalyzer,
) -> FastAPI:
    """Build the application. ``settings`` defaults to ``Settings.from_env()``.

    ``registry_factory`` and ``analyzer_factory`` are handed to the B5
    JobManager, which calls them in its worker thread; tests use them to
    observe or fail jobs. The analyzer used for search comes from
    ``analyzer_factory`` too, so indexing and search always agree.
    """
    config = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services = Services.start(config, registry_factory, analyzer_factory)
        app.state.services = services
        try:
            yield
        finally:
            services.shutdown()
            del app.state.services

    app = FastAPI(
        title="SlideFind API",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url=f"{routes.API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{routes.API_PREFIX}/openapi.json",
    )
    install_error_handlers(app)
    app.add_middleware(HostCheckMiddleware, allowed_hosts=config.allowed_hosts)
    app.include_router(routes.router)
    app.include_router(web.router)
    return app
