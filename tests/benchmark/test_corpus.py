"""The committed corpus, its generator and the synthetic scaling documents."""

import json
from pathlib import Path

from benchmarks import corpus_source
from benchmarks.corpus import SYNTHETIC_UNITS, make_corpus, synthetic_text, write_synthetic
from benchmarks.dataset import BENCHMARK_DIR, load_dataset
from slidefind.parsing import default_registry

COMMITTED = BENCHMARK_DIR / "corpus" / "files"


def unit_texts(path: Path) -> list[dict[str, str]]:
    return [
        {str(name): text for name, text in unit.fields.items()}
        for unit in default_registry().parse(path).units
    ]


def test_the_committed_files_parse_to_the_source_text() -> None:
    registry = default_registry()
    for document in corpus_source.DOCUMENTS:
        parsed = registry.parse(COMMITTED / document.path)
        assert len(parsed.units) == corpus_source.unit_count(document), document.path
        assert all(unit.fields["doc_title"] == document.title for unit in parsed.units)
        if isinstance(document, corpus_source.PptxDoc):
            for unit, slide in zip(parsed.units, document.slides, strict=True):
                assert unit.fields["title"] == slide.title
                assert unit.fields["body"] == slide.body
                assert unit.fields["notes"] == slide.notes
        else:
            for unit, page in zip(parsed.units, document.pages, strict=True):
                # PDF text is wrapped into lines; compare the words.
                assert unit.fields["body"].split() == page.split(), document.path


def test_regenerating_the_corpus_reproduces_it(tmp_path: Path) -> None:
    root = tmp_path / "files"
    manifest = make_corpus(root, tmp_path / "manifest.json")
    committed = load_dataset().manifest
    entries = manifest["files"]
    assert isinstance(entries, list)
    regenerated = {entry["path"]: entry for entry in entries}
    assert set(regenerated) == {f.path for f in committed.files}
    for item in committed.files:
        entry = regenerated[item.path]
        assert (entry["file_type"], entry["units"], entry["expect"]) == (
            item.file_type,
            item.units,
            item.expect,
        )
        if item.file_type == "pdf" or item.expect == "failed":
            # ReportLab writes invariant PDFs: byte-identical.
            assert entry["sha256"] == item.sha256, item.path
        else:
            # python-pptx stamps the time into the package; the content is identical.
            assert unit_texts(root / item.path) == unit_texts(COMMITTED / item.path), item.path
    on_disk = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk == manifest


def test_synthetic_documents_are_deterministic_and_distinct(tmp_path: Path) -> None:
    first, second = synthetic_text(6, seed=9), synthetic_text(6, seed=9)
    assert first == second
    assert len(set(first)) == 6  # no document is a copy of another
    assert synthetic_text(6, seed=10) != first
    units = write_synthetic(tmp_path, 4, seed=9)
    assert units == 4 * SYNTHETIC_UNITS
    written = sorted(p.name for p in (tmp_path / "synthetic").iterdir())
    assert written == ["doc-0000.pdf", "doc-0001.pptx", "doc-0002.pdf", "doc-0003.pptx"]
    for path in (tmp_path / "synthetic").iterdir():
        assert len(default_registry().parse(path).units) == SYNTHETIC_UNITS
    # The parsed PDF text is the generated text.
    pdf_words = " ".join(
        u["body"] for u in unit_texts(tmp_path / "synthetic" / "doc-0000.pdf")
    ).split()
    assert pdf_words == first[0].split()
