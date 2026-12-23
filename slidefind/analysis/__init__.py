"""Text analysis: text to tokens. Knows nothing about files, storage or ranking."""

from .analyzer import (
    ANALYZER_VERSION,
    PROTECTED_SYMBOL_TERMS,
    PROTECTED_WORDS,
    STOPWORDS,
    TextAnalyzer,
)

__all__ = [
    "ANALYZER_VERSION",
    "PROTECTED_SYMBOL_TERMS",
    "PROTECTED_WORDS",
    "STOPWORDS",
    "TextAnalyzer",
]
