"""Tests for the shared shell-pattern to regex converter (C35)."""

from __future__ import annotations

import re

from qpy_rsync.core.search_patterns import (
    compile_glob,
    compile_regex,
    glob_pattern_to_regex_body,
)


def test_glob_star_is_non_greedy_and_matches_everywhere() -> None:
    body = glob_pattern_to_regex_body("basis:*conf")
    assert body == r"basis:.*?conf"
    expression = re.compile(body)
    match = expression.search("found tree basis: /x/.config/y/.config")
    assert match is not None
    assert match.group(0) == "basis: /x/.conf"
    # '*' crosses spaces and slashes.
    assert compile_glob("shiba*").search("image-shiba-small.zip")
    assert compile_glob("a*b").search("a x/b")
    assert compile_glob("?.txt").search("a.txt")
    assert compile_glob("file[0-9].txt").search("file4.txt")


def test_unclosed_bracket_is_a_literal() -> None:
    assert glob_pattern_to_regex_body("[abc") == r"\[abc"
    assert compile_glob("[abc") is not None
    assert compile_regex("(unclosed") is None
    assert compile_regex("image.*shiba.*\\.zip") is not None
