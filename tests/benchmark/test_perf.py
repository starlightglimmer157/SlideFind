"""Timing helpers and summary statistics (no real timing is asserted)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from benchmarks.perf import (
    MIN_SAMPLES_FOR_P95,
    database_size,
    per_second,
    percentile,
    summarize,
    timed,
)


def fake_clock(ticks: list[int]) -> Iterator[int]:
    yield from ticks


def test_timed_measures_between_two_clock_reads() -> None:
    ticks = fake_clock([1_000, 4_500])
    result, elapsed = timed(lambda: "done", clock=lambda: next(ticks))
    assert (result, elapsed) == ("done", 3_500)


def test_nearest_rank_percentile() -> None:
    values = [float(v) for v in range(1, 21)]  # 1..20
    assert percentile(values, 95) == 19.0  # ceil(0.95 * 20) = 19th value
    assert percentile(values, 50) == 10.0
    assert percentile(values, 100) == 20.0
    assert percentile([7.0], 95) == 7.0
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0  # unsorted input
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1.0], 0)


def test_summaries_report_p95_only_with_enough_samples() -> None:
    few = summarize([1_000_000, 3_000_000, 2_000_000])
    assert (few.samples, few.median_ms, few.min_ms, few.max_ms, few.mean_ms) == (
        3,
        2.0,
        1.0,
        3.0,
        2.0,
    )
    assert few.p95_ms is None
    assert few.stdev_ms == pytest.approx(1.0)
    many = summarize([i * 1_000_000 for i in range(1, MIN_SAMPLES_FOR_P95 + 1)])
    assert many.p95_ms == 19.0
    single = summarize([5_000_000])
    assert (single.median_ms, single.stdev_ms, single.p95_ms) == (5.0, None, None)
    assert set(single.as_dict()) == {
        "samples",
        "median_ms",
        "mean_ms",
        "min_ms",
        "max_ms",
        "p95_ms",
        "stdev_ms",
    }
    with pytest.raises(ValueError):
        summarize([])


def test_throughput() -> None:
    assert per_second(36, 500_000_000) == 72.0
    assert per_second(10, 0) is None


def test_database_size_counts_the_wal_files(tmp_path: Path) -> None:
    db = tmp_path / "x.db"
    db.write_bytes(b"x" * 10)
    Path(f"{db}-wal").write_bytes(b"y" * 3)
    assert database_size(db) == {"db": 10, "db_wal": 3, "db_shm": 0, "total": 13}
