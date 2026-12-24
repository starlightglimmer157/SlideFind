"""Timing and summary statistics for the performance measurements.

All timings use ``time.perf_counter_ns``: monotonic, the highest resolution
the platform offers, and unaffected by wall-clock changes. Durations are kept
in nanoseconds and converted to milliseconds only for reports.
"""

import math
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")

MIN_SAMPLES_FOR_P95 = 20  # below this, the 95th percentile is just the maximum


Clock = Callable[[], int]


def timed(operation: Callable[[], T], clock: Clock = time.perf_counter_ns) -> tuple[T, int]:
    """Run ``operation`` once; return its result and the elapsed nanoseconds."""
    start = clock()
    result = operation()
    return result, clock() - start


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile: the ceil(q/100 * n)-th smallest value."""
    if not values:
        raise ValueError("percentile of no values")
    if not 0 < q <= 100:
        raise ValueError(f"q must be in (0, 100], got {q}")
    ordered = sorted(values)
    return ordered[max(1, math.ceil(q / 100 * len(ordered))) - 1]


@dataclass(frozen=True)
class Summary:
    """Distribution of a set of samples, in milliseconds."""

    samples: int
    median_ms: float
    mean_ms: float
    min_ms: float
    max_ms: float
    p95_ms: float | None  # None when samples < MIN_SAMPLES_FOR_P95
    stdev_ms: float | None  # None for a single sample

    def as_dict(self) -> dict[str, float | int | None]:
        return asdict(self)


def summarize(durations_ns: Sequence[int]) -> Summary:
    if not durations_ns:
        raise ValueError("no samples to summarize")
    ms = [d / 1e6 for d in durations_ns]
    return Summary(
        samples=len(ms),
        median_ms=statistics.median(ms),
        mean_ms=statistics.fmean(ms),
        min_ms=min(ms),
        max_ms=max(ms),
        p95_ms=percentile(ms, 95) if len(ms) >= MIN_SAMPLES_FOR_P95 else None,
        stdev_ms=statistics.stdev(ms) if len(ms) > 1 else None,
    )


def per_second(count: int, duration_ns: int) -> float | None:
    """Throughput; None for a zero duration (too fast for the clock)."""
    return count / (duration_ns / 1e9) if duration_ns > 0 else None


def database_size(db_path: Path) -> dict[str, int]:
    """Bytes of the SQLite file and its WAL sidecars (0 when absent)."""
    sizes = {}
    for suffix in ("", "-wal", "-shm"):
        path = Path(f"{db_path}{suffix}")
        sizes[f"db{suffix.replace('-', '_')}"] = path.stat().st_size if path.exists() else 0
    sizes["total"] = sum(sizes.values())
    return sizes
