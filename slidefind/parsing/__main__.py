"""Print a per-file parsing summary for a folder.

Usage: python -m slidefind.parsing <folder>

Every file in the folder is listed. Files the registry does not handle are
reported as unsupported rather than skipped silently.
"""

import sys
from pathlib import Path

from slidefind.models import ParseError

from .common import is_office_lock_file
from .registry import default_registry


def summarize(folder: Path) -> int:
    registry = default_registry()
    files = sorted(p for p in folder.iterdir() if p.is_file())
    parsed = failed = unsupported = pages = slides = warning_count = 0
    for path in files:
        if not registry.supports(path):
            unsupported += 1
            reason = (
                "Office lock file, not a document"
                if is_office_lock_file(path)
                else "not a PDF/PPTX"
            )
            print(f"{path.name}\n  type: -\n  result: UNSUPPORTED ({reason}; not parsed)")
            continue
        try:
            doc = registry.parse(path)
        except ParseError as exc:
            failed += 1
            kind = path.suffix.lower().lstrip(".")
            print(f"{path.name}\n  type: {kind}\n  result: FAILED: {exc}")
            continue
        parsed += 1
        if doc.file_type == "pdf":
            pages += len(doc.units)
        else:
            slides += len(doc.units)
        warning_count += len(doc.warnings)
        numbers = [unit.number for unit in doc.units]
        print(f"{path.name}\n  type: {doc.file_type}\n  result: OK  title: {doc.title!r}")
        print(f"  units: {len(doc.units)}  numbers: {numbers}")
        for unit in doc.units:
            sizes = ", ".join(f"{name}={len(text)}" for name, text in unit.fields.items())
            print(f"    {unit.kind} {unit.number}: {sizes}")
        for message in doc.warnings:
            print(f"  warning: {message}")
    print(
        f"\nfiles={len(files)} parsed={parsed} failed={failed} unsupported={unsupported} "
        f"pdf_pages={pages} pptx_slides={slides} warnings={warning_count}"
    )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m slidefind.parsing <folder>", file=sys.stderr)
        return 2
    folder = Path(argv[1])
    if not folder.is_dir():
        print(f"not a folder: {folder}", file=sys.stderr)
        return 2
    return summarize(folder)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
