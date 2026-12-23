"""A process killed in the middle of a document write leaves the old version.

The child process starts replacing a document and is killed while its
transaction is open (old units deleted, new units inserted, not committed).
"""

import subprocess
import sys
import textwrap
import time
from pathlib import Path

from slidefind.index import IndexStore
from tests.unit.index_support import (
    NO_ORPHANS,
    PARSER_VERSIONS,
    FakeAnalyzer,
    counts,
    document,
    orphans,
    unit,
)

REPO_ROOT = Path(__file__).parents[2]

CHILD = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    import slidefind.index.writer as writer_module
    from slidefind.index import IndexStore
    from tests.unit.index_support import PARSER_VERSIONS, FakeAnalyzer, document, unit

    db_path, marker = Path(sys.argv[1]), Path(sys.argv[2])
    real_encode = writer_module.encode_positions

    def stall(positions):
        marker.write_text("inside transaction")
        time.sleep(60)  # killed here
        return real_encode(positions)

    writer_module.encode_positions = stall
    with IndexStore.open(db_path) as store:
        store.writer(PARSER_VERSIONS).upsert_document(
            1, "h1", document([unit(n, body="replacement text") for n in range(1, 50)]),
            FakeAnalyzer(),
        )
    """
)


def test_killed_writer_leaves_previous_version(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    marker = tmp_path / "marker"
    with IndexStore.open(db_path) as store:
        collection = store.repository.add_collection("root")
        assert collection.id == 1
        store.writer(PARSER_VERSIONS).upsert_document(
            collection.id,
            "h1",
            document([unit(1, body="original text"), unit(2, body="two")]),
            FakeAnalyzer(),
        )
        before = counts(store)

    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(db_path), str(marker)], cwd=REPO_ROOT
    )
    try:
        deadline = time.monotonic() + 30
        while not marker.exists():
            assert child.poll() is None, "child exited before reaching the transaction"
            assert time.monotonic() < deadline, "child never reached the transaction"
            time.sleep(0.05)
        child.kill()
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()

    with IndexStore.open(db_path) as store:
        assert counts(store) == before
        assert len(store.reader.postings(1, "original", "exact")) == 1
        assert store.reader.postings(1, "replacement", "exact") == []
        assert store.reader.stats(1).unit_count == 2
        assert orphans(store) == NO_ORPHANS
        assert store._connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
