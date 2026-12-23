"""Print tokens for the SPEC examples, or for text given on the command line.

Usage:
    python -m slidefind.analysis            # SPEC examples
    python -m slidefind.analysis "some text"
"""

import sys

from .analyzer import ANALYZER_VERSION, TextAnalyzer

SPEC_EXAMPLES = (
    "C++, C#",
    "A*",
    "O(n log n)",
    "TCP/IP",
    "x_i, 3.14",
    "Dijkstra's",
    "n\u00b2",
)


def show(analyzer: TextAnalyzer, text: str) -> None:
    print(f"input: {text!r}")
    for token in analyzer.analyze(text):
        span = text[token.start : token.end]
        print(
            f"  pos={token.position:<3} exact={token.exact!r:<14} stem={token.stem!r:<14} "
            f"[{token.start}:{token.end}] {span!r}"
        )


def main(argv: list[str]) -> int:
    analyzer = TextAnalyzer()
    print(ANALYZER_VERSION)
    for text in argv[1:] or SPEC_EXAMPLES:
        show(analyzer, text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
