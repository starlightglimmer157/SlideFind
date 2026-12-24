"""Loading and validating the benchmark dataset.

A dataset is four files, named in ``benchmarks/benchmark.toml``:

- the corpus manifest (``corpus/manifest.json``): every file with its SHA-256,
  type, expected number of units and whether it should index or fail;
- ``queries.csv``: query_id, split, text, need, answerable, features, type;
- ``qrels.csv``: query_id, file, unit_number, grade (SPEC label format);
- the corpus files themselves.

A unit is identified by ``<file path relative to the corpus root>#<number>``,
for example ``algorithms/graph-algorithms.pptx#4``: stable across machines and
independent of database row ids.

Validation collects every problem and raises one DatasetError listing them.
"""

import csv
import hashlib
import json
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .metrics import GRADES, Cutoffs

BENCHMARK_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = BENCHMARK_DIR / "benchmark.toml"

SPLITS = ("dev", "test")
FILE_TYPES = ("pdf", "pptx")
JUDGMENT_MODES = ("complete", "pooled")
METHODS = ("bm25f", "bm25", "tfidf", "overlap")
FEATURES = (
    "term",  # one bare word
    "multi_term",  # several bare words, OR-combined
    "phrase",  # a quoted phrase
    "phrase_order",  # the words of an existing phrase in the wrong order
    "stem",  # an inflected form that should match by stem
    "exact_inflection",  # a phrase whose inflection differs from the text
    "technical",  # C++, C#, TCP/IP, O(n log n), B-tree, 404 ...
    "ambiguous",  # a word with an unrelated second sense in the corpus
    "title",  # the answer is in a slide title
    "doc_title",  # the words occur in document titles
    "notes",  # the answer is only in speaker notes
    "body",  # the answer is in body text
    "no_answer",  # nothing in the corpus is relevant
    "stop_words",  # only stop words
    "filter",  # uses the type filter
    "vocabulary_mismatch",  # relevant units use different words than the query
)
QUERY_COLUMNS = ("query_id", "split", "text", "need", "answerable", "features", "type")
QREL_COLUMNS = ("query_id", "file", "unit_number", "grade")


class DatasetError(ValueError):
    """The dataset is invalid. ``problems`` lists every problem found."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = list(problems)
        super().__init__("invalid benchmark dataset:\n  - " + "\n  - ".join(self.problems))


def unit_key(path: str, number: int) -> str:
    """Stable unit identifier, e.g. ``web/http-fundamentals.pdf#2``."""
    return f"{path}#{number}"


@dataclass(frozen=True)
class CorpusFile:
    path: str  # relative to the corpus root, "/" separated
    sha256: str
    size: int
    file_type: str
    units: int | None  # pages or slides; None for files expected to fail
    expect: str  # "indexed" or "failed"
    title: str


@dataclass(frozen=True)
class Manifest:
    name: str
    licence: str
    files: tuple[CorpusFile, ...]
    corpus_sha256: str

    def file(self, path: str) -> CorpusFile | None:
        return next((f for f in self.files if f.path == path), None)

    @property
    def unit_count(self) -> int:
        return sum(f.units or 0 for f in self.files)


@dataclass(frozen=True)
class Query:
    query_id: str
    split: str
    text: str  # sent to SlideFind exactly as written
    need: str  # the information need the judgments were written against
    answerable: bool
    features: tuple[str, ...]
    file_type: str | None  # the search's type filter, or None


@dataclass(frozen=True)
class Judgment:
    query_id: str
    file: str
    unit_number: int
    grade: int

    @property
    def key(self) -> str:
        return unit_key(self.file, self.unit_number)


@dataclass(frozen=True)
class RunSettings:
    iterations: int = 3  # measured repetitions of each timed operation
    warmup: int = 1  # untimed repetitions before measuring
    warm_passes: int = 5  # timed passes over all queries after the cold pass
    scale: tuple[int, ...] = (0, 40, 160)  # synthetic documents added per scaling step
    seed: int = 9
    methods: tuple[str, ...] = METHODS
    memory: bool = True  # measure peak Python memory in a separate indexing run


@dataclass
class Dataset:
    name: str
    root: Path  # corpus root (the folder that is indexed)
    manifest: Manifest
    queries: tuple[Query, ...]
    judgments: tuple[Judgment, ...]
    judgment_mode: str
    cutoffs: Cutoffs
    run: RunSettings
    config_path: Path
    manifest_path: Path
    _by_query: dict[str, dict[str, int]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for judgment in self.judgments:
            self._by_query.setdefault(judgment.query_id, {})[judgment.key] = judgment.grade

    def grades(self, query_id: str) -> Mapping[str, int]:
        """Explicit judgments of one query: unit key -> grade."""
        return self._by_query.get(query_id, {})

    def relevant_grades(self, query_id: str) -> list[int]:
        return [g for g in self.grades(query_id).values() if g > 0]

    def query(self, query_id: str) -> Query:
        return next(q for q in self.queries if q.query_id == query_id)


# --- reading --------------------------------------------------------------------------


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def corpus_digest(files: Iterable[tuple[str, str]]) -> str:
    """SHA-256 over sorted ``path\\0sha256\\n`` lines: one hash for the whole corpus."""
    digest = hashlib.sha256()
    for path, sha in sorted(files):
        digest.update(f"{path}\0{sha}\n".encode())
    return digest.hexdigest()


def read_csv(path: Path, columns: tuple[str, ...], problems: list[str]) -> list[dict[str, str]]:
    if not path.is_file():
        problems.append(f"{path.name}: file not found ({path})")
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = tuple(reader.fieldnames or ())
        if header != columns:
            problems.append(
                f"{path.name}: columns must be {','.join(columns)}, got {','.join(header)}"
            )
            return []
        rows = []
        for line, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                problems.append(f"{path.name}:{line}: wrong number of fields")
                continue
            rows.append(
                {key: value.strip() if key != "text" else value for key, value in row.items()}
            )
        return rows


def load_manifest(
    path: Path, root: Path, problems: list[str], *, verify: bool = True
) -> Manifest | None:
    if not path.is_file():
        problems.append(f"manifest not found: {path}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        problems.append(f"manifest is not valid JSON: {exc}")
        return None
    files: list[CorpusFile] = []
    seen: set[str] = set()
    for index, entry in enumerate(data.get("files") or []):
        where = f"manifest file #{index + 1}"
        try:
            item = CorpusFile(
                path=str(entry["path"]),
                sha256=str(entry["sha256"]),
                size=int(entry["size"]),
                file_type=str(entry["file_type"]),
                units=None if entry["units"] is None else int(entry["units"]),
                expect=str(entry["expect"]),
                title=str(entry.get("title", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"{where}: missing or invalid field ({exc})")
            continue
        relative = PurePosixPath(item.path)
        if relative.is_absolute() or ".." in relative.parts or "\\" in item.path:
            problems.append(f"{where}: path must be relative and '/' separated: {item.path}")
            continue
        if item.path in seen:
            problems.append(f"{where}: duplicate path {item.path}")
        seen.add(item.path)
        if item.file_type not in FILE_TYPES:
            problems.append(f"{item.path}: file_type must be pdf or pptx")
        if item.expect not in ("indexed", "failed"):
            problems.append(f"{item.path}: expect must be 'indexed' or 'failed'")
        if item.expect == "indexed" and (item.units is None or item.units < 1):
            problems.append(f"{item.path}: an indexed file needs units >= 1")
        if item.expect == "failed" and item.units is not None:
            problems.append(f"{item.path}: a file expected to fail has units null")
        if verify:
            on_disk = root / relative
            if not on_disk.is_file():
                problems.append(f"{item.path}: listed in the manifest but missing from {root}")
            elif file_sha256(on_disk) != item.sha256:
                problems.append(
                    f"{item.path}: SHA-256 differs from the manifest "
                    "(the corpus changed; regenerate with 'python -m benchmarks make-corpus')"
                )
        files.append(item)
    if not files and not problems:
        problems.append("the manifest lists no files")
    if verify and root.is_dir():
        listed = {f.path for f in files}
        for extra in sorted(p for p in root.rglob("*") if p.is_file()):
            relative_path = extra.relative_to(root).as_posix()
            if relative_path not in listed:
                problems.append(f"{relative_path}: in the corpus folder but not in the manifest")
    elif verify:
        problems.append(f"corpus folder not found: {root}")
    digest = corpus_digest((f.path, f.sha256) for f in files)
    recorded = data.get("corpus_sha256")
    if files and recorded and recorded != digest:
        problems.append("manifest corpus_sha256 does not match its file list")
    return Manifest(
        name=str(data.get("name", "")),
        licence=str(data.get("licence", "")),
        files=tuple(files),
        corpus_sha256=digest,
    )


def parse_queries(rows: list[dict[str, str]], problems: list[str]) -> list[Query]:
    queries: list[Query] = []
    seen: set[str] = set()
    for line, row in enumerate(rows, start=2):
        where = f"queries.csv:{line}"
        query_id = row["query_id"]
        if not query_id:
            problems.append(f"{where}: empty query_id")
            continue
        if query_id in seen:
            problems.append(f"{where}: duplicate query_id {query_id}")
        seen.add(query_id)
        if row["split"] not in SPLITS:
            problems.append(f"{where}: split must be dev or test, got {row['split']!r}")
        if not row["text"]:
            problems.append(f"{where}: empty query text")
        if not row["need"]:
            problems.append(f"{where}: every query needs a written information need")
        if row["answerable"] not in ("yes", "no"):
            problems.append(f"{where}: answerable must be yes or no")
        features = tuple(f for f in row["features"].split(";") if f)
        unknown = [f for f in features if f not in FEATURES]
        if unknown:
            problems.append(f"{where}: unknown features {unknown}")
        if not features:
            problems.append(f"{where}: at least one feature tag is required")
        file_type = row["type"] or None
        if file_type is not None and file_type not in FILE_TYPES:
            problems.append(f"{where}: type must be empty, pdf or pptx")
        queries.append(
            Query(
                query_id,
                row["split"],
                row["text"],
                row["need"],
                row["answerable"] == "yes",
                features,
                file_type,
            )
        )
    if not queries and not any(p.startswith("queries.csv") for p in problems):
        problems.append("queries.csv: no queries")
    return queries


def parse_judgments(
    rows: list[dict[str, str]],
    queries: list[Query],
    manifest: Manifest | None,
    problems: list[str],
) -> list[Judgment]:
    known = {q.query_id: q for q in queries}
    judgments: list[Judgment] = []
    seen: set[tuple[str, str, int]] = set()
    for line, row in enumerate(rows, start=2):
        where = f"qrels.csv:{line}"
        try:
            number = int(row["unit_number"])
            grade = int(row["grade"])
        except ValueError:
            problems.append(f"{where}: unit_number and grade must be integers")
            continue
        query = known.get(row["query_id"])
        if query is None:
            problems.append(f"{where}: unknown query_id {row['query_id']!r}")
            continue
        if grade not in GRADES:
            problems.append(f"{where}: grade must be 0, 1 or 2, got {grade}")
        key = (row["query_id"], row["file"], number)
        if key in seen:
            problems.append(
                f"{where}: duplicate judgment for {row['query_id']} {unit_key(row['file'], number)}"
            )
        seen.add(key)
        if manifest is not None:
            corpus_file = manifest.file(row["file"])
            if corpus_file is None:
                problems.append(f"{where}: file {row['file']!r} is not in the manifest")
            elif corpus_file.units is None or not 1 <= number <= corpus_file.units:
                problems.append(f"{where}: {row['file']} has no unit {number}")
            elif grade > 0 and query.file_type and corpus_file.file_type != query.file_type:
                problems.append(
                    f"{where}: {query.query_id} filters to {query.file_type} "
                    f"but judges a {corpus_file.file_type} unit relevant"
                )
        judgments.append(Judgment(row["query_id"], row["file"], number, grade))
    for query in queries:
        relevant = [j for j in judgments if j.query_id == query.query_id and j.grade > 0]
        if query.answerable and not relevant:
            problems.append(f"{query.query_id}: answerable but has no judgment with grade > 0")
        if not query.answerable and relevant:
            problems.append(f"{query.query_id}: answerable=no but has relevant judgments")
        if not query.answerable and "no_answer" not in query.features:
            problems.append(f"{query.query_id}: unanswerable queries carry the no_answer feature")
    return judgments


def _positive_int(value: Any, name: str, problems: list[str], minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        problems.append(f"benchmark.toml: {name} must be an integer >= {minimum}, got {value!r}")
        return minimum
    return value


def corpus_paths(config_path: Path = DEFAULT_CONFIG) -> tuple[Path, Path]:
    """(corpus root, manifest path) from the configuration, without validating
    anything else; used to (re)build the corpus."""
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))["dataset"]
        return (config_path.parent / data["corpus"]).resolve(), (
            config_path.parent / data["manifest"]
        ).resolve()
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError) as exc:
        raise DatasetError(
            [f"cannot read corpus and manifest paths from {config_path}: {exc}"]
        ) from None


def load_dataset(config_path: Path = DEFAULT_CONFIG, *, verify_files: bool = True) -> Dataset:
    """Load and validate everything. Raises DatasetError listing every problem."""
    problems: list[str] = []
    if not config_path.is_file():
        raise DatasetError([f"configuration not found: {config_path}"])
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise DatasetError([f"benchmark.toml is not valid TOML: {exc}"]) from None
    base = config_path.parent
    data = config.get("dataset", {})
    metrics = config.get("metrics", {})
    run = config.get("run", {})
    for section in ("dataset", "metrics", "run"):
        if not isinstance(config.get(section, {}), dict):
            problems.append(f"benchmark.toml: [{section}] must be a table")
    missing = [key for key in ("name", "corpus", "manifest", "queries", "qrels") if key not in data]
    if missing:
        raise DatasetError([f"benchmark.toml: [dataset] is missing {', '.join(missing)}"])

    mode = data.get("judgments", "complete")
    if mode not in JUDGMENT_MODES:
        problems.append(f"benchmark.toml: judgments must be one of {JUDGMENT_MODES}, got {mode!r}")
    try:
        cutoffs = Cutoffs(
            precision=_positive_int(metrics.get("precision_k", 5), "precision_k", problems),
            recall=_positive_int(metrics.get("recall_k", 10), "recall_k", problems),
            ndcg=_positive_int(metrics.get("ndcg_k", 10), "ndcg_k", problems),
        )
    except ValueError as exc:
        problems.append(str(exc))
        cutoffs = Cutoffs()
    if cutoffs.depth > 50:
        problems.append("benchmark.toml: cut-offs above 50 exceed the search API's limit")

    methods = tuple(run.get("methods", METHODS))
    bad_methods = [m for m in methods if m not in METHODS]
    if bad_methods or not methods or "bm25f" not in methods:
        problems.append(f"benchmark.toml: methods must be a subset of {METHODS} including bm25f")
    scale = run.get("scale", [0, 40, 160])
    if not isinstance(scale, list) or not all(
        isinstance(s, int) and not isinstance(s, bool) and s >= 0 for s in scale
    ):
        problems.append("benchmark.toml: scale must be a list of integers >= 0")
        scale = [0]
    settings = RunSettings(
        iterations=_positive_int(run.get("iterations", 3), "iterations", problems),
        warmup=_positive_int(run.get("warmup", 1), "warmup", problems, minimum=0),
        warm_passes=_positive_int(run.get("warm_passes", 5), "warm_passes", problems),
        scale=tuple(scale),
        seed=_positive_int(run.get("seed", 9), "seed", problems, minimum=0),
        methods=methods,
        memory=bool(run.get("memory", True)),
    )

    root = (base / data["corpus"]).resolve()
    manifest_path = (base / data["manifest"]).resolve()
    manifest = load_manifest(manifest_path, root, problems, verify=verify_files)
    queries = parse_queries(read_csv(base / data["queries"], QUERY_COLUMNS, problems), problems)
    judgments = parse_judgments(
        read_csv(base / data["qrels"], QREL_COLUMNS, problems), queries, manifest, problems
    )
    if problems:
        raise DatasetError(problems)
    assert manifest is not None
    return Dataset(
        name=str(data["name"]),
        root=root,
        manifest=manifest,
        queries=tuple(queries),
        judgments=tuple(judgments),
        judgment_mode=mode,
        cutoffs=cutoffs,
        run=settings,
        config_path=config_path.resolve(),
        manifest_path=manifest_path,
    )
