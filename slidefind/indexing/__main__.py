"""Index a folder from the command line and print the report.

Usage: python -m slidefind.indexing <database> <folder> [--full]

The folder is registered as a collection (by its resolved path) the first
time. Running the command again indexes incrementally.
"""

import argparse
import sys

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore, StorageError
from slidefind.parsing import default_registry

from .pipeline import Indexer
from .scanner import RootUnavailableError, resolve_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m slidefind.indexing")
    parser.add_argument("database")
    parser.add_argument("folder")
    parser.add_argument("--full", action="store_true", help="re-parse every file")
    args = parser.parse_args(argv)

    try:
        root = str(resolve_root(args.folder))
    except RootUnavailableError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        store = IndexStore.open(args.database)
    except StorageError as exc:
        print(exc, file=sys.stderr)
        return 2
    with store:
        collection = store.repository.find_collection(root) or store.repository.add_collection(
            root
        )
        try:
            report = Indexer(store, default_registry(), TextAnalyzer()).run(
                collection.id, full=args.full
            )
        except RootUnavailableError as exc:
            print(exc, file=sys.stderr)
            return 2
        stats = store.reader.stats(collection.id)

    print(f"collection {collection.id}: {root}")
    print(
        f"discovered={report.discovered} unchanged={report.unchanged} indexed={report.indexed} "
        f"relinked={report.relinked} failed={report.failed} duplicates={report.duplicates} "
        f"unsupported={report.unsupported} removed={report.removed} "
        f"documents_deleted={report.documents_deleted} complete={report.complete}"
    )
    print(f"units={stats.unit_count}")
    for issue in report.issues:
        print(f"  {issue.kind}: {issue.path}: {issue.message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
