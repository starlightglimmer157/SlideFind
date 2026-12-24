"""Building the evaluation corpus and the synthetic documents for scaling runs.

``make_corpus`` writes the committed corpus from ``corpus_source`` and its
manifest. ``write_synthetic`` writes extra, deterministic filler documents for
the scaling measurements; they are generated at run time and never committed.
"""

import json
import random
import shutil
from pathlib import Path

from . import corpus_source
from .corpus_source import CORRUPT_BYTES, CORRUPT_FILE, DOCUMENTS, LICENCE, PdfDoc
from .dataset import corpus_digest, file_sha256
from .docgen import SlideSpec, write_pdf, write_pptx

MANIFEST_NAME = "slidefind-eval-v1"


def make_corpus(root: Path, manifest_path: Path) -> dict[str, object]:
    """(Re)write every corpus file under ``root`` and the manifest. Returns the manifest.

    Existing files under ``root`` are removed first so the folder holds exactly
    the corpus. PDFs come out byte-identical every time; PPTX files do not
    (python-pptx stamps the time into the package), so their hashes change.
    """
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    entries: list[dict[str, object]] = []
    for document in DOCUMENTS:
        path = root / document.path
        if isinstance(document, PdfDoc):
            write_pdf(path, document.pages, document.title)
            file_type = "pdf"
        else:
            write_pptx(path, document.slides, document.title)
            file_type = "pptx"
        entries.append(
            _entry(
                root,
                document.path,
                file_type,
                corpus_source.unit_count(document),
                "indexed",
                document.title,
            )
        )
    corrupt = root / CORRUPT_FILE
    corrupt.parent.mkdir(parents=True, exist_ok=True)
    corrupt.write_bytes(CORRUPT_BYTES)
    entries.append(_entry(root, CORRUPT_FILE, "pptx", None, "failed", ""))
    entries.sort(key=lambda e: str(e["path"]))
    manifest: dict[str, object] = {
        "name": MANIFEST_NAME,
        "licence": LICENCE,
        "generated_by": "python -m benchmarks make-corpus (benchmarks/corpus_source.py)",
        "corpus_sha256": corpus_digest((str(e["path"]), str(e["sha256"])) for e in entries),
        "files": entries,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _entry(
    root: Path, relative: str, file_type: str, units: int | None, expect: str, title: str
) -> dict[str, object]:
    path = root / relative
    return {
        "path": relative,
        "sha256": file_sha256(path),
        "size": path.stat().st_size,
        "file_type": file_type,
        "units": units,
        "expect": expect,
        "title": title,
    }


# --- synthetic documents for scaling ------------------------------------------------------

# Words from the evaluation topics, so the extra documents lengthen real posting
# lists, mixed with general words. The text is grammatical nonsense on purpose:
# it is filler for timing, never judged, and never used for quality metrics.
TOPIC_WORDS = (
    "heap",
    "queue",
    "priority",
    "graph",
    "vertex",
    "edge",
    "path",
    "search",
    "tree",
    "sort",
    "array",
    "index",
    "query",
    "table",
    "http",
    "request",
    "status",
    "api",
    "server",
    "client",
    "template",
    "memory",
    "pointer",
    "stack",
    "algorithm",
)
GENERAL_WORDS = (
    "report",
    "summary",
    "project",
    "team",
    "review",
    "budget",
    "plan",
    "design",
    "result",
    "schedule",
    "update",
    "process",
    "system",
    "network",
    "customer",
    "service",
    "quality",
    "policy",
    "training",
    "meeting",
    "office",
    "travel",
    "data",
    "model",
    "value",
    "level",
    "order",
    "record",
    "market",
    "product",
    "support",
    "detail",
    "change",
    "option",
    "method",
    "source",
    "number",
    "measure",
    "range",
)
SYNTHETIC_UNITS = 3  # pages or slides per synthetic document


def _sentence(rng: random.Random) -> str:
    words = [
        rng.choice(TOPIC_WORDS) if rng.random() < 0.3 else rng.choice(GENERAL_WORDS)
        for _ in range(rng.randint(8, 16))
    ]
    return " ".join(words).capitalize() + "."


def _paragraph(rng: random.Random, sentences: int) -> str:
    return " ".join(_sentence(rng) for _ in range(sentences))


def write_synthetic(root: Path, count: int, seed: int) -> int:
    """Write ``count`` synthetic documents under ``root/synthetic``; return their units.

    Document i alternates PDF and PPTX and is generated from
    ``random.Random(f"{seed}:{i}")``, so its text is the same on every run and
    differs from every other document (no duplicated files).
    """
    for index in range(count):
        rng = random.Random(f"{seed}:{index}")
        title = f"Synthetic document {index:04d}"
        if index % 2 == 0:
            pages = [_paragraph(rng, 6) for _ in range(SYNTHETIC_UNITS)]
            write_pdf(root / "synthetic" / f"doc-{index:04d}.pdf", pages, title)
        else:
            slides = [
                SlideSpec(_sentence(rng).rstrip("."), _paragraph(rng, 3), _sentence(rng))
                for _ in range(SYNTHETIC_UNITS)
            ]
            write_pptx(root / "synthetic" / f"doc-{index:04d}.pptx", slides, title)
    return count * SYNTHETIC_UNITS


def synthetic_text(count: int, seed: int) -> list[str]:
    """The text ``write_synthetic`` would write, for determinism checks."""
    texts = []
    for index in range(count):
        rng = random.Random(f"{seed}:{index}")
        if index % 2 == 0:
            texts.append("\n".join(_paragraph(rng, 6) for _ in range(SYNTHETIC_UNITS)))
        else:
            parts = []
            for _ in range(SYNTHETIC_UNITS):
                parts.extend([_sentence(rng), _paragraph(rng, 3), _sentence(rng)])
            texts.append("\n".join(parts))
    return texts
