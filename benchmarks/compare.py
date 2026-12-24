"""Comparing two benchmark reports.

Quality must match exactly on the same corpus, dataset and SlideFind version:
every ranking, grade and metric is compared. Timings are expected to differ
and are listed as ratios, never treated as a mismatch.
"""

import json
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    target = path / "report.json" if path.is_dir() else path
    data: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    return data


def quality_fingerprint(report: dict[str, Any]) -> dict[str, Any]:
    """The deterministic part of a report: rankings, grades, metrics, aggregates."""
    return {
        "corpus_sha256": report["dataset"]["corpus_sha256"],
        "config": {k: report["config"][k] for k in ("dataset", "judgments", "cutoffs", "depth")},
        "indexing_check": {k: v for k, v in report["indexing_check"].items()},
        "quality": report["quality"],
    }


def _diff(a: Any, b: Any, path: str, out: list[str], limit: int = 50) -> None:
    if len(out) >= limit:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a or key not in b:
                out.append(f"{path}.{key}: only in {'second' if key not in a else 'first'} report")
            else:
                _diff(a[key], b[key], f"{path}.{key}", out, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} items vs {len(b)}")
        for index, (x, y) in enumerate(zip(a, b, strict=False)):  # lengths compared above
            _diff(x, y, f"{path}[{index}]", out, limit)
    elif a != b:
        out.append(f"{path}: {a!r} != {b!r}")


def quality_differences(first: dict[str, Any], second: dict[str, Any]) -> list[str]:
    differences: list[str] = []
    _diff(quality_fingerprint(first), quality_fingerprint(second), "", differences)
    return differences


def timing_ratios(first: dict[str, Any], second: dict[str, Any]) -> list[tuple[str, float, float]]:
    """(measurement, first ms, second ms) for the headline timings."""

    def pick(report: dict[str, Any]) -> dict[str, float]:
        perf = report["performance"]
        values = {
            "full index median": perf["indexing"]["full"]["median_ms"],
            "no-change index median": perf["indexing"]["no_change"]["median_ms"],
            "warm query median": perf["query_latency"]["warm"]["median_ms"],
        }
        if "cold" in perf["query_latency"]:
            values["cold query median"] = perf["query_latency"]["cold"]["median_ms"]
        return values

    a, b = pick(first), pick(second)
    return [(name, a[name], b[name]) for name in a if name in b]


def _run_line(label: str, report: dict[str, Any]) -> str:
    env = report["environment"]
    return f"{label} {env['timestamp_utc']}  commit {env['git']['commit']}"


def describe(first: dict[str, Any], second: dict[str, Any]) -> tuple[bool, list[str]]:
    """(quality identical, human-readable lines)."""
    differences = quality_differences(first, second)
    lines = [
        _run_line("first: ", first),
        _run_line("second:", second),
        "",
    ]
    if differences:
        lines.append(f"Quality DIFFERS ({len(differences)} differences shown):")
        lines += [f"  {d}" for d in differences]
    else:
        lines.append("Quality identical: same rankings, grades and metrics.")
    lines += ["", "Timings (expected to vary between runs):"]
    for name, a, b in timing_ratios(first, second):
        ratio = f"x{b / a:.2f}" if a else "n/a"
        lines.append(f"  {name}: {a:.3f} ms -> {b:.3f} ms ({ratio})")
    return not differences, lines
