"""Writing the benchmark report: JSON, CSV and Markdown, all from one result.

Files written to the output directory:

- ``report.json``: everything (configuration, environment, dataset, per-query
  results with rankings, aggregates, performance, warnings, limitations).
- ``query_metrics.csv``: one row per method and query.
- ``query_latency.csv``: one row per query (BM25F cold and warm latency).
- ``performance.csv``: one row per performance measurement.
- ``report.md``: the human-readable report.
"""

import csv
import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

FILES = ("report.json", "query_metrics.csv", "query_latency.csv", "performance.csv", "report.md")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _write_csv(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow([_cell(v) for v in row])


def metric_names(report: dict[str, Any]) -> list[str]:
    cut = report["config"]["cutoffs"]
    return [
        f"precision@{cut['precision']}",
        f"recall@{cut['recall']}",
        "reciprocal_rank",
        f"ndcg@{cut['ndcg']}",
    ]


def query_metric_rows(report: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    names = metric_names(report)
    header = [
        "method",
        "query_id",
        "split",
        "text",
        "type",
        "features",
        "answerable",
        "total",
        *names,
        "first_relevant_rank",
        "unjudged_retrieved",
        "ties",
        "tie_at_cutoff",
        "retrieved",
        "grades",
        "error",
    ]
    rows = []
    for method, data in report["quality"]["methods"].items():
        for q in data["queries"]:
            rows.append(
                [
                    method,
                    q["query_id"],
                    q["split"],
                    q["text"],
                    q["type"],
                    ";".join(q["features"]),
                    q["answerable"],
                    q["total"],
                    *[q["metrics"][n] for n in names],
                    q["first_relevant_rank"],
                    q["unjudged_retrieved"],
                    q["ties"],
                    q["tie_at_cutoff"],
                    "|".join(r["unit"] for r in q["results"]),
                    "|".join(str(r["grade"]) for r in q["results"]),
                    q["error"],
                ]
            )
    return header, rows


def performance_rows(report: dict[str, Any]) -> list[list[Any]]:
    perf = report["performance"]
    rows: list[list[Any]] = []

    def summary(section: str, name: str, data: dict[str, Any]) -> None:
        for key in ("median_ms", "mean_ms", "min_ms", "max_ms", "p95_ms", "stdev_ms"):
            rows.append([section, f"{name}_{key[:-3]}", data[key], "ms", data["samples"]])

    def indexing(section: str, data: dict[str, Any]) -> None:
        summary(section, "full_index", data["full"])
        summary(section, "no_change_index", data["no_change"])
        for key, value in data["files"].items():
            rows.append([section, f"files_{key}", value, "files", data["measured_runs"]])
        rows.append([section, "units_indexed", data["units"], "units", data["measured_runs"]])
        rows.append(
            [
                section,
                "units_per_second",
                data["units_per_second"],
                "units/s",
                data["measured_runs"],
            ]
        )
        rows.append(
            [
                section,
                "files_per_second",
                data["files_per_second"],
                "files/s",
                data["measured_runs"],
            ]
        )
        for key, value in data["index_bytes"].items():
            rows.append([section, f"index_bytes_{key}", value, "bytes", 1])

    indexing("indexing", perf["indexing"])
    if perf["memory"]:
        rows.append(
            ["memory", "peak_python_bytes", perf["memory"]["peak_python_bytes"], "bytes", 1]
        )
    latency = perf["query_latency"]
    if "cold" in latency:
        summary("query_latency", "cold", latency["cold"])
    summary("query_latency", "warm", latency["warm"])
    for step in perf["scaling"]:
        section = f"scaling_{step['synthetic_documents']}"
        rows.append([section, "files", step["files"], "files", 1])
        indexing(section, step["indexing"])
        summary(section, "query_warm", step["query_latency_warm"])
    return rows


def write_reports(report: dict[str, Any], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    header, rows = query_metric_rows(report)
    _write_csv(out_dir / "query_metrics.csv", header, rows)
    _write_csv(
        out_dir / "query_latency.csv",
        ["query_id", "cold_ms", "warm_median_ms", "warm_samples", "error"],
        (
            [q["query_id"], q["cold_ms"], q["warm_median_ms"], q["warm_samples"], q["error"]]
            for q in report["performance"]["query_latency"]["per_query"]
        ),
    )
    _write_csv(
        out_dir / "performance.csv",
        ["section", "measurement", "value", "unit", "samples"],
        performance_rows(report),
    )
    (out_dir / "report.md").write_text(markdown(report), encoding="utf-8")
    return [out_dir / name for name in FILES]


# --- Markdown -------------------------------------------------------------------------------


def _num(value: Any, digits: int = 4) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _ms(value: float | None) -> str:
    return "–" if value is None else f"{value:.3f}"


def _table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |")
    return lines


def _latency_row(name: str, s: dict[str, Any]) -> list[str]:
    return [
        name,
        str(s["samples"]),
        _ms(s["median_ms"]),
        _ms(s["p95_ms"]),
        _ms(s["min_ms"]),
        _ms(s["max_ms"]),
        _ms(s["mean_ms"]),
    ]


LATENCY_HEADER = ["", "samples", "median ms", "p95 ms", "min ms", "max ms", "mean ms"]


def markdown(report: dict[str, Any]) -> str:
    env = report["environment"]
    cfg = report["config"]
    ds = report["dataset"]
    quality = report["quality"]["methods"]
    names = metric_names(report)
    primary = quality[report["quality"]["primary_method"]]
    out: list[str] = ["# SlideFind benchmark report", ""]
    out += [
        "Generated by `python -m benchmarks run` from an actual run. "
        "Nothing here is typed by hand.",
        "",
    ]

    out += ["## Overview", ""]
    git = env["git"]
    out += _table(
        ["Item", "Value"],
        [
            ["Date (UTC)", env["timestamp_utc"]],
            [
                "SlideFind",
                f"{env['dependencies'].get('slidefind')} at {git['commit'] or 'unknown commit'}"
                + (" (uncommitted changes)" if git["dirty"] else ""),
            ],
            ["Python", f"{env['python']} ({env['python_implementation']})"],
            ["Platform", env["platform"]],
            ["Machine", f"{env['machine']}, {env['cpu_count']} logical CPUs"],
            [
                "Dependencies",
                ", ".join(f"{k} {v}" for k, v in env["dependencies"].items() if k != "slidefind"),
            ],
            [
                "Cut-offs",
                f"P@{cfg['cutoffs']['precision']}, R@{cfg['cutoffs']['recall']}, "
                f"nDCG@{cfg['cutoffs']['ndcg']}, RR within the top {cfg['depth']}",
            ],
            [
                "Runs",
                f"{cfg['settings']['warmup']} warm-up + "
                f"{cfg['settings']['iterations']} measured index runs; "
                f"{cfg['settings']['warm_passes']} warm query passes; "
                f"scaling {cfg['settings']['scale']}",
            ],
        ],
    )
    out.append("")

    out += ["## Dataset", ""]
    out += _table(
        ["Item", "Value"],
        [
            ["Name", ds["name"]],
            ["Corpus SHA-256", f"`{ds['corpus_sha256']}`"],
            [
                "Files",
                f"{ds['files']} ({ds['pdf_files']} PDF, {ds['pptx_files']} PPTX; "
                f"{ds['files_expected_to_fail']} deliberately broken)",
            ],
            ["Units", f"{ds['units']} ({ds['pdf_pages']} PDF pages, {ds['pptx_slides']} slides)"],
            [
                "Queries",
                f"{ds['queries']} ({ds['answerable_queries']} answerable; "
                f"dev {ds['queries_by_split']['dev']}, test {ds['queries_by_split']['test']})",
            ],
            [
                "Judgments",
                f"{ds['judgments']} rows, {ds['relevant_judgments']} with grade > 0; "
                f"mode: {cfg['judgments']}",
            ],
            ["Licence", ds["licence"]],
        ],
    )
    check = report["indexing_check"]
    out += [
        "",
        f"Indexing check: {check['discovered']} files discovered, {check['indexed']} indexed, "
        f"{check['relinked']} linked to identical content, {check['failed']} failed, "
        f"{check['units']} units in the index.",
    ]
    for issue in check["issues"]:
        out.append(f"- `{issue['path']}`: {issue['kind']}: {issue['message']}")
    if check["manifest_mismatches"]:
        out += ["", "**The index does not match the manifest:**", ""]
        out += [f"- {m}" for m in check["manifest_mismatches"]]
    out.append("")

    out += [
        "## Method",
        "",
        "Each query runs through SlideFind's `SearchService` exactly as the API runs it, on a "
        "temporary database built by the B5 indexer from the corpus. Judgments use grades 0, 1 "
        "and 2; grade > 0 is relevant. P@K divides by K, so a query with R < K relevant units "
        "can reach at most R/K. R@K and nDCG@K use every unit judged relevant. nDCG uses the "
        "gain 2^grade - 1 and the discount log2(rank + 1). RR is 1/rank of the first relevant "
        f"result within the top {cfg['depth']}, else 0. Averages are macro-averages over "
        "answerable queries (every query weighs the same); unanswerable queries are reported "
        "separately. A query that raises an error counts as 0. Results without a judgment row "
        "count as not relevant.",
        "",
    ]

    out += ["## Search quality", "", "### Aggregates (answerable queries)", ""]
    rows = []
    for data in quality.values():
        for scope, group in [
            ("all", data["summary"]["overall"]),
            *[(s, g) for s, g in data["summary"]["by_split"].items()],
        ]:
            rows.append(
                [
                    data["label"],
                    scope,
                    group["queries"],
                    *[_num(group["metrics"].get(n)) for n in names],
                    group["failed"],
                ]
            )
    out += _table(["Method", "Scope", "n", *names, "failed"], rows)
    out.append("")

    out += ["### By feature (BM25F)", ""]
    out += _table(
        ["Feature", "n", *names],
        [
            [feature, group["queries"], *[_num(group["metrics"].get(n)) for n in names]]
            for feature, group in primary["summary"]["by_feature"].items()
        ],
    )
    out.append("")

    out += ["### Unanswerable queries (BM25F)", ""]
    na = primary["summary"]["no_answer"]
    out.append(
        f"{na['queries']} queries have no relevant unit. {na['returned_nothing']} returned nothing."
    )
    for item in na["returned_results"]:
        query = next(q for q in primary["queries"] if q["query_id"] == item["query_id"])
        out.append(f"- {item['query_id']} `{query['text']}` returned {item['total']} results.")
    out.append("")
    summary = primary["summary"]
    if summary["queries_with_ties_at_cutoff"]:
        out.append(
            "Queries whose result at the cut-off ties with the next one (the order between "
            "equal scores is by unit id): "
            f"{', '.join(summary['queries_with_ties_at_cutoff'])}."
        )
        out.append("")
    mode_note = (
        "complete judgments: these were considered and found not relevant"
        if cfg["judgments"] == "complete"
        else "pooled judgments: these were never judged"
    )
    out.append(
        f"Retrieved results without a judgment row: {summary['unjudged_retrieved']} "
        f"(counted as not relevant; {mode_note})."
    )
    out.append("")
    distractors = [q for q in primary["queries"] if q["distractors_in_top_k"]]
    if distractors:
        out.append(
            "Deliberate distractors (units explicitly judged 0) in the top "
            f"{cfg['cutoffs']['precision']}:"
        )
        out += [
            f"- {q['query_id']} `{q['text']}`: " + ", ".join(q["distractors_in_top_k"])
            for q in distractors
        ]
        out.append("")

    out += ["### Per query (BM25F)", ""]
    out += _table(
        [
            "Query",
            "Split",
            "Text",
            "Features",
            "Total",
            *names,
            "First relevant",
            "Top results (grade)",
        ],
        [
            [
                q["query_id"],
                q["split"],
                f"`{q['text']}`" + (f" type={q['type']}" if q["type"] else ""),
                ", ".join(q["features"]),
                q["total"],
                *[_num(q["metrics"][n]) for n in names],
                _num(q["first_relevant_rank"]),
                ", ".join(f"{r['unit']} ({r['grade']})" for r in q["results"][:5])
                + (" …" if len(q["results"]) > 5 else "")
                + (f" ERROR: {q['error']}" if q["error"] else ""),
            ]
            for q in primary["queries"]
        ],
    )
    out.append("")
    weak = [
        q for q in primary["queries"] if q["answerable"] and (q["metrics"][names[3]] or 0) < 0.5
    ]
    out += ["### Weakest answerable queries (BM25F, nDCG below 0.5)", ""]
    if weak:
        out += [
            f"- {q['query_id']} `{q['text']}`: nDCG {_num(q['metrics'][names[3]])}, "
            f"recall {_num(q['metrics'][names[1]])} ({', '.join(q['features'])})"
            for q in weak
        ]
    else:
        out.append("None.")
    out.append("")

    perf = report["performance"]
    idx = perf["indexing"]
    out += [
        "## Performance",
        "",
        f"Clock: {perf['clock']}. Measurements, not pass/fail thresholds.",
        "",
        "### Indexing the corpus",
        "",
    ]
    out += _table(
        ["Measurement", "Value"],
        [
            [
                "Runs",
                f"{idx['warmup_runs']} warm-up (untimed) + {idx['measured_runs']} measured, "
                "each on a new database",
            ],
            [
                "Files discovered / indexed / failed",
                f"{idx['files'].get('discovered')} / {idx['files'].get('indexed')} "
                f"(+{idx['files'].get('relinked')} linked) / {idx['files'].get('failed')}",
            ],
            ["Units indexed", idx["units"]],
            [
                "Full index, median",
                f"{_ms(idx['full']['median_ms'])} ms (min {_ms(idx['full']['min_ms'])}, "
                f"max {_ms(idx['full']['max_ms'])})",
            ],
            ["No-change re-index, median", f"{_ms(idx['no_change']['median_ms'])} ms"],
            [
                "Throughput (median run)",
                f"{_num(idx['units_per_second'], 1)} units/s, "
                f"{_num(idx['files_per_second'], 1)} files/s",
            ],
            ["Index size", f"{idx['index_bytes'].get('total')} bytes"],
            [
                "Peak Python memory while indexing",
                f"{perf['memory']['peak_python_bytes']} bytes"
                if perf["memory"]
                else "not measured",
            ],
        ],
    )
    out += ["", "### Query latency (BM25F, full search including snippets)", ""]
    lat = perf["query_latency"]
    rows = []
    if "cold" in lat:
        rows.append(_latency_row("cold (first pass, new connection)", lat["cold"]))
    rows.append(_latency_row(f"warm ({lat['warm_passes']} passes)", lat["warm"]))
    out += _table(LATENCY_HEADER, rows)
    out += ["", "p95 is shown only with at least 20 samples.", ""]
    if perf["scaling"]:
        out += [
            "### Scaling",
            "",
            "Each step indexes the corpus plus N generated filler documents (alternating PDF "
            "and PPTX, 3 units each, deterministic text from a fixed seed; no file is a copy "
            "of another).",
            "",
        ]
        out += _table(
            [
                "Synthetic docs",
                "Files",
                "Units",
                "Full index median ms",
                "Units/s",
                "No-change median ms",
                "Warm query median ms",
                "Warm query p95 ms",
            ],
            [
                [
                    s["synthetic_documents"],
                    s["files"],
                    s["units"],
                    _ms(s["indexing"]["full"]["median_ms"]),
                    _num(s["indexing"]["units_per_second"], 1),
                    _ms(s["indexing"]["no_change"]["median_ms"]),
                    _ms(s["query_latency_warm"]["median_ms"]),
                    _ms(s["query_latency_warm"]["p95_ms"]),
                ]
                for s in perf["scaling"]
            ],
        )
        out.append("")
    if report["warnings"]:
        out += ["## Warnings", ""] + [f"- {w}" for w in report["warnings"]] + [""]
    out += ["## Limitations", ""] + [f"- {item}" for item in report["limitations"]] + [""]
    return "\n".join(out)
