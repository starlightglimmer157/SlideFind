"""The judgments review document stays in sync with queries.csv and qrels.csv."""

from benchmarks.dataset import load_dataset
from benchmarks.review import REVIEW_PATH, render, unit_labels


def test_committed_review_matches_the_judgments() -> None:
    # Compare bytes: the file is generated with "\n" line endings on every platform.
    expected = render().encode("utf-8")
    assert REVIEW_PATH.read_bytes().replace(b"\r\n", b"\n") == expected, (
        "benchmarks/JUDGMENTS_REVIEW.md is stale: run `python -m benchmarks.review`"
    )


def test_every_judgment_is_listed_with_its_unit_content() -> None:
    dataset = load_dataset(verify_files=False)
    labels = unit_labels()
    text = render(dataset)
    for judgment in dataset.judgments:
        assert judgment.key in labels, judgment.key
        assert f"| {judgment.grade} | `{judgment.key}` |" in text
    for query in dataset.queries:
        assert f"\n## {query.query_id}\n" in text


def test_rendering_does_not_change_the_dataset() -> None:
    before = load_dataset(verify_files=False)
    render(before)
    after = load_dataset(verify_files=False)
    assert before.judgments == after.judgments and before.queries == after.queries
