"""Application services and the FastAPI dependencies that hand them to routes.

SQLite connections can only be used by the thread that opened them, and
FastAPI may run a dependency's setup, the route and the dependency's
teardown on different worker threads. So routes receive ``Services`` and
open a store themselves with ``with services.open_store() as store:``,
which keeps each connection inside one thread.
"""

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from slidefind.index import IndexStore
from slidefind.indexing import JobManager
from slidefind.models import Analyzer
from slidefind.parsing import ParserRegistry
from slidefind.search import SearchService

from .config import Settings

logger = logging.getLogger("slidefind.api")


class Services:
    """Process-wide objects: settings, the shared analyzer and the job manager.

    Created by the application's lifespan, never at import time.
    """

    def __init__(self, settings: Settings, analyzer: Analyzer, jobs: JobManager) -> None:
        self.settings = settings
        self.analyzer = analyzer
        self.jobs = jobs

    @classmethod
    def start(
        cls,
        settings: Settings,
        registry_factory: Callable[[], ParserRegistry],
        analyzer_factory: Callable[[], Analyzer],
    ) -> "Services":
        """Open the database once, creating the schema if the file is new, so
        a bad path or a foreign database fails at startup rather than on the
        first request. Raises StorageError."""
        IndexStore.open(settings.db_path).close()
        jobs = JobManager(settings.db_path, registry_factory, analyzer_factory)
        return cls(settings, analyzer_factory(), jobs)

    def open_store(self) -> IndexStore:
        """A new store for the calling thread. Close it (use ``with``)."""
        return IndexStore.open(self.settings.db_path)

    def search_service(self, store: IndexStore) -> SearchService:
        """B6's SearchService over ``store``, with the shared analyzer and BM25F."""
        return SearchService.from_store(store, self.analyzer)

    def shutdown(self) -> None:
        active = self.jobs.active()
        if active is not None:
            # Jobs cannot be cancelled. The worker is a daemon thread and every
            # file is written in its own transaction, so stopping mid-job
            # leaves the index consistent; the next run finishes the work.
            logger.warning("shutting down while indexing job %d is %s", active.id, active.state)


def get_services(request: Request) -> Services:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, Services):
        raise RuntimeError("application services are not started; run the app's lifespan")
    return services


ServicesDep = Annotated[Services, Depends(get_services)]
