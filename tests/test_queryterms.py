"""Tests for aoast.queryterms."""

import pytest

from aoast import queryterms
from aoast.errors import AoastError

_EXPECTED_STOPWORDS = frozenset(
    "a an the and or but if then than so as of to in on at for from by with about into over "
    "under after before between during without within across per via is are was were be been "
    "being am do does did doing done have has had having can could should would will shall may "
    "might must i me my we us our you your he him his she her it its they them their this that "
    "these those there here what which who whom whose when where why how not no yes all any "
    "some each every both either neither more most less least very too also just only own same "
    "other such use used using make made get got give given take taken go goes going went keep "
    "keeps kept need needs want wants like likely".split()
)


def test_stopwords_exact_140_words() -> None:
    assert len(_EXPECTED_STOPWORDS) == 140
    assert queryterms.STOPWORDS == _EXPECTED_STOPWORDS


def test_parse_query_validation_and_normalization() -> None:
    assert queryterms.parse_query("What's the Server's Port?") == [
        "what",
        "s",
        "the",
        "server",
        "s",
        "port",
    ]
    assert queryterms.parse_query("Keep keep") == ["keep", "keep"]

    too_long = "a" * 1001
    too_many = " ".join(["word"] * 21)
    with pytest.raises(AoastError, match="search needs at least one word"):
        queryterms.parse_query("   ___  ")
    with pytest.raises(AoastError, match="search takes at most 1000 characters"):
        queryterms.parse_query(too_long)
    with pytest.raises(AoastError, match="search takes at most 20 words"):
        queryterms.parse_query(too_many)


def test_content_words_and_distinct_stems() -> None:
    parsed = queryterms.parse_query("what's the server's port port")
    assert queryterms.content_words(parsed) == ["server", "port"]

    # All-stopword and single-letter queries keep distinct words for AND search
    assert queryterms.content_words(queryterms.parse_query("what is the is")) == [
        "what",
        "is",
        "the",
    ]
    assert queryterms.content_words(queryterms.parse_query("a b a")) == ["a", "b"]

    assert queryterms.distinct_stems(["net", "network", "run", "net"]) == ["network", "run"]
