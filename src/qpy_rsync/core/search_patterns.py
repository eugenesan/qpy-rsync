"""Shell-pattern and regular-expression matching for list and log searches."""

from __future__ import annotations

import re


def glob_pattern_to_regex_body(pattern: str) -> str:
    """Translate a shell glob into a regular expression body.

    Matching is unanchored: patterns match anywhere in the candidate, and
    ``*`` also crosses spaces and slashes. ``*`` is non-greedy, so a match
    ends at the first completion (searching for ``basis:*conf`` highlights
    up to the first ``conf``, not the last one on the line). An unclosed
    ``[`` is a literal. Dot does not match newlines, so log-line patterns
    stay within their line.
    """
    body: list[str] = []
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if character == "*":
            body.append(".*?")
        elif character == "?":
            body.append(".")
        elif character == "[":
            end = index + 1
            if end < len(pattern) and pattern[end] in "!^":
                end += 1
            if end < len(pattern) and pattern[end] == "]":
                end += 1
            while end < len(pattern) and pattern[end] != "]":
                end += 1
            if end >= len(pattern):
                body.append(r"\[")
            else:
                char_class = pattern[index + 1 : end]
                if char_class.startswith("!"):
                    char_class = "^" + char_class[1:]
                body.append("[" + char_class + "]")
                index = end
        else:
            body.append(re.escape(character))
        index += 1
    return "".join(body)


def compile_glob(pattern: str) -> re.Pattern[str] | None:
    """Compile an unanchored, case-insensitive glob; None when unclosed."""
    try:
        return re.compile(glob_pattern_to_regex_body(pattern), re.IGNORECASE)
    except re.error:
        return None


def compile_regex(pattern: str) -> re.Pattern[str] | None:
    """Compile a case-insensitive regular expression; None when invalid."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None
