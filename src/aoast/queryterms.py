"""Query normalization, stopword removal, and stem deduplication."""

from collections.abc import Sequence
import re

from aoast.errors import AoastError

MAX_QUERY_WORDS = 20
MAX_QUERY_CHARS = 1000
_WORD_RE = re.compile(r"[^\W_]+")

STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "than",
        "so",
        "as",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "from",
        "by",
        "with",
        "about",
        "into",
        "over",
        "under",
        "after",
        "before",
        "between",
        "during",
        "without",
        "within",
        "across",
        "per",
        "via",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "am",
        "do",
        "does",
        "did",
        "doing",
        "done",
        "have",
        "has",
        "had",
        "having",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "i",
        "me",
        "my",
        "we",
        "us",
        "our",
        "you",
        "your",
        "he",
        "him",
        "his",
        "she",
        "her",
        "it",
        "its",
        "they",
        "them",
        "their",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "not",
        "no",
        "yes",
        "all",
        "any",
        "some",
        "each",
        "every",
        "both",
        "either",
        "neither",
        "more",
        "most",
        "less",
        "least",
        "very",
        "too",
        "also",
        "just",
        "only",
        "own",
        "same",
        "other",
        "such",
        "use",
        "used",
        "using",
        "make",
        "made",
        "get",
        "got",
        "give",
        "given",
        "take",
        "taken",
        "go",
        "goes",
        "going",
        "went",
        "keep",
        "keeps",
        "kept",
        "need",
        "needs",
        "want",
        "wants",
        "like",
        "likely",
    }
)


def parse_query(text: str) -> list[str]:
    """Validate and split `text` into lowercase word tokens, preserving order and duplicates."""
    if len(text) > MAX_QUERY_CHARS:
        raise AoastError(f"search takes at most {MAX_QUERY_CHARS} characters")
    words = _WORD_RE.findall(text.lower())
    if not words:
        raise AoastError("search needs at least one word")
    if len(words) > MAX_QUERY_WORDS:
        raise AoastError(f"search takes at most {MAX_QUERY_WORDS} words")
    return words


def content_words(words: Sequence[str]) -> list[str]:
    """Return distinct non-stopword terms longer than 1 char, or distinct input words if empty."""
    unique = list(dict.fromkeys(words))
    filtered = [word for word in unique if len(word) > 1 and word not in STOPWORDS]
    return filtered or unique


def _has_longer_extension(word: str, words: Sequence[str]) -> bool:
    return any(other != word and other.startswith(word) for other in words)


def distinct_stems(words: Sequence[str]) -> list[str]:
    """Drop words that are a proper prefix of another word in `words`."""
    unique = list(dict.fromkeys(words))
    return [word for word in unique if not _has_longer_extension(word, unique)]
