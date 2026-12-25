"""``slidefind serve``: run the API and web UI on 127.0.0.1 with Uvicorn.

Usage: slidefind serve [--db PATH] [--port N]
       python -m slidefind.api serve [--db PATH] [--port N]

There is deliberately no ``--host`` option: SlideFind has no authentication
and only listens on the loopback interface (SPEC, "Security").
"""

import argparse
import os
import sys
from pathlib import Path

import uvicorn

from slidefind.index import IndexStore, StorageError

from .app import create_app
from .config import BIND_HOST, DB_ENV_VAR, DEFAULT_DB_PATH, DEFAULT_PORT, Settings


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port must be between 1 and 65535, got {port}")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="slidefind", description="SlideFind local search")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help=f"run the API and web UI on {BIND_HOST}")
    serve.add_argument(
        "--db",
        default=os.environ.get(DB_ENV_VAR) or DEFAULT_DB_PATH,
        help=f"index database file, created if missing (default: ${DB_ENV_VAR} or "
        f"{DEFAULT_DB_PATH})",
    )
    serve.add_argument("--port", type=_port, default=DEFAULT_PORT, help="default: %(default)s")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Open (and create, if missing) the index once before starting Uvicorn so
    # an unusable --db path fails with one line instead of a startup traceback.
    try:
        IndexStore.open(args.db).close()
    except StorageError as exc:
        print(f"slidefind serve: {exc}", file=sys.stderr)
        return 2
    app = create_app(Settings(db_path=Path(args.db)))
    print(f"SlideFind on http://{BIND_HOST}:{args.port}/  (API docs: /api/docs, index: {args.db})")
    uvicorn.run(app, host=BIND_HOST, port=args.port)
    return 0
