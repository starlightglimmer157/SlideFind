"""``python -m benchmarks``: run, validate, compare, pool and make-corpus.

Exit codes: 0 success; 1 the run completed but something is wrong (a query
failed, the index does not match the manifest, two reports differ in
quality); 2 invalid arguments or an invalid dataset.
"""

import argparse
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from . import compare as compare_module
from .corpus import make_corpus
from .dataset import (
    BENCHMARK_DIR,
    DEFAULT_CONFIG,
    METHODS,
    QUERY_COLUMNS,
    DatasetError,
    corpus_paths,
    load_dataset,
    parse_queries,
    read_csv,
)
from .pool import pool
from .report import write_reports
from .runner import run_benchmark

DEFAULT_RESULTS = BENCHMARK_DIR / "results"


def _ints(value: str) -> tuple[int, ...]:
    try:
        numbers = tuple(int(part) for part in value.split(",") if part.strip() != "")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected comma-separated integers, got {value!r}"
        ) from None
    if any(n < 0 for n in numbers):
        raise argparse.ArgumentTypeError("values must be >= 0")
    return numbers


def _methods(value: str) -> tuple[str, ...]:
    methods = tuple(m.strip() for m in value.split(",") if m.strip())
    unknown = [m for m in methods if m not in METHODS]
    if unknown or "bm25f" not in methods:
        raise argparse.ArgumentTypeError(f"choose from {','.join(METHODS)}, including bm25f")
    return methods


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


def _non_negative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m benchmarks", description="SlideFind benchmark")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="index the corpus, evaluate and measure; write reports")
    run.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    run.add_argument(
        "--out", type=Path, help="output folder (default: benchmarks/results/<UTC time>)"
    )
    run.add_argument(
        "--quick",
        action="store_true",
        help="1 measured run, no warm-up, 1 warm pass, no scaling, no memory run",
    )
    run.add_argument("--iterations", type=_positive)
    run.add_argument("--warmup", type=_non_negative)
    run.add_argument("--warm-passes", type=_positive)
    run.add_argument(
        "--scale", type=_ints, help="synthetic documents per scaling step, e.g. 0,40,160"
    )
    run.add_argument(
        "--methods", type=_methods, help=f"comma-separated subset of {','.join(METHODS)}"
    )
    run.add_argument("--no-memory", action="store_true", help="skip the tracemalloc indexing run")

    validate = commands.add_parser(
        "validate", help="check the configuration, manifest, queries and judgments"
    )
    validate.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    comp = commands.add_parser("compare", help="compare two reports (folders or report.json files)")
    comp.add_argument("first", type=Path)
    comp.add_argument("second", type=Path)

    pooled = commands.add_parser(
        "pool", help="export unlabelled candidates from all methods for judging"
    )
    pooled.add_argument("--corpus", type=Path, required=True, help="folder to index (read only)")
    pooled.add_argument("--queries", type=Path, default=BENCHMARK_DIR / "queries.csv")
    pooled.add_argument("--out", type=Path, required=True, help="CSV to write")
    pooled.add_argument("--depth", type=_positive, default=10)

    make = commands.add_parser(
        "make-corpus", help="rewrite the corpus files and manifest from corpus_source.py"
    )
    make.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    return parser


def _print(message: str) -> None:
    print(message, flush=True)


def _invalid(error: DatasetError) -> int:
    print(str(error), file=sys.stderr)
    return 2


def cmd_run(args: argparse.Namespace) -> int:
    try:
        dataset = load_dataset(args.config)
    except DatasetError as error:
        return _invalid(error)
    settings = dataset.run
    if args.quick:
        settings = replace(settings, iterations=1, warmup=0, warm_passes=1, scale=(), memory=False)
    overrides = {
        "iterations": args.iterations,
        "warmup": args.warmup,
        "warm_passes": args.warm_passes,
        "scale": args.scale,
        "methods": args.methods,
    }
    settings = replace(settings, **{k: v for k, v in overrides.items() if v is not None})
    if args.no_memory:
        settings = replace(settings, memory=False)
    out = args.out or DEFAULT_RESULTS / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    _print(
        f"SlideFind benchmark: {dataset.name}, {len(dataset.queries)} queries, "
        f"{len(dataset.manifest.files)} files"
    )
    report = run_benchmark(dataset, settings, progress=_print)
    paths = write_reports(report, out)
    primary = report["quality"]["methods"]["bm25f"]["summary"]["overall"]
    _print("")
    _print(
        f"BM25F over {primary['queries']} answerable queries: "
        + ", ".join(f"{k} {v:.4f}" for k, v in primary["metrics"].items() if v is not None)
    )
    _print("Reports:")
    for path in paths:
        _print(f"  {path}")
    for warning in report["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    return 1 if report["warnings"] else 0


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        dataset = load_dataset(args.config)
    except DatasetError as error:
        return _invalid(error)
    answerable = sum(1 for q in dataset.queries if q.answerable)
    _print(f"{dataset.name}: valid")
    _print(
        f"  corpus: {len(dataset.manifest.files)} files, {dataset.manifest.unit_count} units, "
        f"sha256 {dataset.manifest.corpus_sha256}"
    )
    _print(
        f"  queries: {len(dataset.queries)} ({answerable} answerable, "
        f"{len(dataset.queries) - answerable} without an answer)"
    )
    _print(f"  judgments: {len(dataset.judgments)} rows ({dataset.judgment_mode})")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        first, second = compare_module.load(args.first), compare_module.load(args.second)
    except (OSError, ValueError, KeyError) as error:
        print(f"cannot read reports: {error}", file=sys.stderr)
        return 2
    identical, lines = compare_module.describe(first, second)
    for line in lines:
        _print(line)
    return 0 if identical else 1


def cmd_pool(args: argparse.Namespace) -> int:
    problems: list[str] = []
    queries = parse_queries(read_csv(args.queries, QUERY_COLUMNS, problems), problems)
    if problems:
        return _invalid(DatasetError(problems))
    if not args.corpus.is_dir():
        print(f"corpus folder not found: {args.corpus}", file=sys.stderr)
        return 2
    count = pool(args.corpus, queries, args.out, args.depth)
    _print(f"Wrote {count} unlabelled candidates to {args.out}")
    return 0


def cmd_make_corpus(args: argparse.Namespace) -> int:
    try:
        root, manifest_path = corpus_paths(args.config)
    except DatasetError as error:
        return _invalid(error)
    manifest = make_corpus(root, manifest_path)
    files = manifest["files"]
    count = len(files) if isinstance(files, list) else 0
    _print(f"Wrote {count} files to {root} and {manifest_path}")
    _print("Run 'python -m benchmarks validate' to check the judgments against it.")
    return 0


COMMANDS = {
    "run": cmd_run,
    "validate": cmd_validate,
    "compare": cmd_compare,
    "pool": cmd_pool,
    "make-corpus": cmd_make_corpus,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return COMMANDS[args.command](args)
