"""Search an existing index from the command line.

Usage: python -m slidefind.search <database> <collection_id> <query> [--type pdf|pptx]
       [--name TEXT] [--limit N] [--offset N]
"""

import argparse
import sys
from pathlib import Path

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore, NotFoundError, StorageError

from .query import QueryTooLongError
from .service import DEFAULT_LIMIT, SearchService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m slidefind.search")
    parser.add_argument("database")
    parser.add_argument("collection_id", type=int)
    parser.add_argument("query")
    parser.add_argument("--type", dest="file_type", choices=["pdf", "pptx"])
    parser.add_argument("--name")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args(argv)

    # Searching never creates an index: a mistyped path must not leave an
    # empty database behind.
    if not Path(args.database).is_file():
        print(f"index database not found: {args.database}", file=sys.stderr)
        return 2
    try:
        store = IndexStore.open(args.database)
    except StorageError as exc:
        print(exc, file=sys.stderr)
        return 2
    with store:
        service = SearchService.from_store(store, TextAnalyzer())
        try:
            page = service.search(
                args.collection_id,
                args.query,
                file_type=args.file_type,
                name=args.name,
                limit=args.limit,
                offset=args.offset,
            )
        except (QueryTooLongError, ValueError, NotFoundError) as exc:
            print(exc, file=sys.stderr)
            return 2

    query = page.query
    print(f"query: {query.text!r}")
    print(f"  phrases: {[p.text for p in query.phrases]}")
    print(f"  bare terms (stem): {[t.stem for t in query.bare_terms]}")
    print(f"  dropped stop words: {list(query.dropped_stopwords)}")
    print(f"total={page.total} took_ms={page.took_ms:.1f}")
    for rank, result in enumerate(page.results, start=page.offset + 1):
        print(
            f"{rank}. {result.document_name} {result.unit_kind} {result.unit_number}"
            f"  score={result.score:.4f}  section={result.section!r}"
        )
        snippet = result.snippet
        marked = snippet.text
        for start, end in reversed(snippet.highlights):
            marked = f"{marked[:start]}[{marked[start:end]}]{marked[end:]}"
        print(f"   {snippet.field}: {marked}")
        print("   " + ", ".join(f"{t.term}={t.score:.4f}" for t in result.explanation))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
