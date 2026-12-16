"""Keyword / subject value helpers for DataCite-style metadata.

Shared by poster-repo-to-json and envision-discovery:

* :func:`split_subject`: split a lumped keyword string ("a; b, c") into keywords,
  bracket-aware, so taxonomy terms and normal phrases stay whole.
* :func:`subject_key`: the comparison key for deduplicating subjects (case and
  spacing aside).
"""
from __future__ import annotations

import re
import unicodedata


_SUBJECT_HEADER_RE = re.compile(
    r"^\s*(?:"
    r"key\s*words?\s+and\s+subjects?"
    r"|(?:key\s*words?|subjects?|topics?)(?::|\s+[-–—]\s+)"
    r")\s*",
    re.I,
)

_BLOB_MIN_CHARS = 80

_BLOB_MIN_TOKENS = 8

_ACRONYM_SPLIT_RE = re.compile(r"(\([A-Z0-9][A-Za-z0-9]{0,7}\))\s+(?=[A-Z])")


def _split_top_level(value):
    """Bracket-aware split on top-level ',' / ';' OR any run of 2+ spaces. Delimiters
    inside (), [], {} are ignored (taxonomy terms stay whole); single spaces are kept
    (a normal phrase like "Machine Learning" is not split)."""
    parts, depth, cur, i, n = [], 0, "", 0, len(value)
    while i < n:
        ch = value[i]
        if ch in "([{":
            depth += 1
            cur += ch
            i += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
            cur += ch
            i += 1
        elif depth == 0 and ch in ",;":
            parts.append(cur)
            cur = ""
            i += 1
        elif depth == 0 and ch == " " and i + 1 < n and value[i + 1] == " ":
            parts.append(cur)
            cur = ""
            while i < n and value[i] == " ":
                i += 1
        else:
            cur += ch
            i += 1
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def _split_keyword_blob(part):
    """Only a long BLOB (> _BLOB_MIN_CHARS chars or > _BLOB_MIN_TOKENS tokens) is split
    further, and only when it holds 2+ parenthetical-acronym boundaries (a list like
    "Extended Reality (XR) Virtual Reality (VR) ..."), so a single legit subject with
    one parenthetical is never split."""
    if len(part) <= _BLOB_MIN_CHARS and len(part.split()) <= _BLOB_MIN_TOKENS:
        return [part]
    if len(_ACRONYM_SPLIT_RE.findall(part)) < 2:
        return [part]
    pieces = _ACRONYM_SPLIT_RE.sub(r"\1\n", part).split("\n")
    return [p.strip() for p in pieces if p.strip()]


def split_subject(value: str):
    """Split a lumped keyword string into individual keywords. Strips a leading
    "Keywords and subjects"/"Keywords:"/"Subjects:"/"Topics:" header, then splits on
    top-level commas/semicolons AND runs of 2+ spaces (bracket-aware), then splits a
    remaining long keyword BLOB after repeated parenthetical acronyms. Conservative:
    single-spaced normal phrases and bracketed taxonomy terms stay whole."""
    s = _SUBJECT_HEADER_RE.sub("", value, count=1)
    out = []
    for part in _split_top_level(s):
        out.extend(_split_keyword_blob(part))
    return out


def subject_key(v) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(v)).casefold().split())
