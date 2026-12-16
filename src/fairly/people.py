"""Creator (person) name checks for DataCite-style metadata.

Shared by poster-repo-to-json and envision-discovery so both clean creators the
same way:

* :func:`creator_name_is_junk`: a creator name that is not a real author
  (placeholder, template text, URL, email, ORCID string, work-package label, bare
  initials).
* :func:`split_name_affiliation`: split "Name - University of X" into the name and
  the affiliation that bled into it.
* :func:`same_author`: two name forms of one person (initials, accents, middle
  initials, family/given order), conservatively.
* :func:`is_placeholder`: placeholder values ("n/a", "unknown", "not specified").
"""
from __future__ import annotations

import re
import unicodedata

from .repair import has_word


URL_RE = re.compile(r"https?://|www\.", re.I)

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

ORCID_RE = re.compile(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dxX]\b")

TEMPLATE_NAME_RE = re.compile(
    r"\b(lastname|firstname|first ?name|last ?name|author ?name|your ?name|"
    r"full ?name|name ?here|forename)\b", re.I)

ORG_RE = re.compile(
    r"\b(universit|institut|college|department|laborator|hospital|clinic|"
    r"centre|center|school|faculty|academ|gmbh|corporation|company|"
    r"foundation|ministry|council|society|associat)"
    r"|\b(ltd|inc|university|college)\b", re.I)

PLACEHOLDERS = frozenset({
    "", "not specified", "unspecified", "not applicable", "n/a", "na",
    "none", "null", "unknown", "not found", "tbd", "tba", "-",
    "name of conference", "conference name", "conference name here",
    "conference name not found", "conference not found", "no conference",
    "not available", "not provided", "unnamed conference", "others", "other",
    "city, country", "location", "venue", "conference url",
    "conference organizer or institution name", "institution name",
})


def is_placeholder(v) -> bool:
    """True for None or any placeholder/junk string value."""
    if v is None:
        return True
    if not isinstance(v, str):
        return False
    s = v.strip().lower()
    return s in PLACEHOLDERS or "not specified" in s or "not found" in s


def fold_name(name) -> str:
    n = unicodedata.normalize("NFKD", str(name or ""))
    n = "".join(c for c in n if not unicodedata.combining(c))
    return re.sub(r"[^a-zA-Z ,]", " ", n).lower()


def has_name_token(n) -> bool:
    """A real word in any script (fairly.repair.has_word): Latin "Ng", Cyrillic
    "Попова", Devanagari, or two Han/Kana/Hangul characters ("李, 杰"); bare Latin
    initials ("M., A", "D") hold none."""
    return has_word(n)


def is_work_package_label(n) -> bool:
    return bool(re.match(r"^\s*WP\s*\d", str(n), re.I)) or "work package" in str(n).lower()


def creator_name_is_junk(name) -> bool:
    """A creator name that is clearly not a real author: placeholder, unfilled
    template, conference/institution-as-author, url/email, an ORCID string, a project
    work-package label, or a name with no real word in any script (bare initials like
    "M., A" or "D"). Chinese, Japanese, Cyrillic or Devanagari names are real."""
    n = str(name).strip() if name is not None else ""
    if not n:
        return True
    if (is_placeholder(name) or n.lower().startswith("conference")
            or EMAIL_RE.search(n) or URL_RE.search(n) or TEMPLATE_NAME_RE.search(n)
            or ORCID_RE.search(n)):
        return True
    if re.fullmatch(r"et\s*\.?\s*al\.?", n, re.I):   # "et al" alone is not an author
        return True
    if is_work_package_label(n):
        return True                                  # project work-package label
    return not has_name_token(n)


def split_name_affiliation(name):
    """If a creator name has an appended ' - Organisation' (affiliation text that
    bled into the name field), split it off. Returns (clean_name, affiliation)."""
    s = str(name)
    if " - " in s:
        left, right = s.rsplit(" - ", 1)
        if left.strip() and ORG_RE.search(right):
            return left.strip(), right.strip()
    return s, None


def _name_signals(name):
    """Accent-stripped (full 2+ letter tokens, single-letter initials)."""
    toks = fold_name(name).replace(",", " ").split()
    return (frozenset(t for t in toks if len(t) >= 2),
            frozenset(t for t in toks if len(t) == 1))


def _given_compatible(ga, gb) -> bool:
    """Positionally compare two given-name token lists: full tokens must match,
    an initial matches a token with the same first letter, and a shorter list
    (missing trailing middle names) is fine."""
    for x, y in zip(ga, gb):
        if len(x) == 1 or len(y) == 1:
            if x[0] != y[0]:
                return False
        elif x != y:
            return False
    return True


def family_given(name):
    """(family, given, has_comma) preserving original characters."""
    s = str(name).strip()
    if "," in s:
        fam, giv = s.split(",", 1)
        return fam.strip(), giv.strip(), True
    return s, "", False


def same_author(a, b) -> bool:
    """True if two creator names denote the same person under different forms
    (initials vs full given, accents, middle initials, family/given order).
    Conservative: two names that each carry a distinct full given/family token
    are different."""
    # Both in "Family, Given" form: compare family exactly, given positionally
    # (handles middle initials like "G. C." vs "Gina C.").
    fa_f, fa_g, ha = family_given(a)
    fb_f, fb_g, hb = family_given(b)
    if ha and hb:
        fam_a = set(fold_name(fa_f).split())
        fam_b = set(fold_name(fb_f).split())
        if not fam_a or fam_a != fam_b:
            return False
        return _given_compatible(fold_name(fa_g).split(), fold_name(fb_g).split())

    fa, ia = _name_signals(a)
    fb, ib = _name_signals(b)
    if not fa or not fb or not (fa & fb):
        return False
    only_a, only_b = fa - fb, fb - fa
    if only_a and only_b:
        return False
    if not only_a and not only_b:
        # identical full tokens: distinguish only if both give conflicting initials
        return not (ia and ib and ia.isdisjoint(ib))
    # exactly one side has extra full tokens; the other is the abbreviated form,
    # so its initials must be consistent with those extra tokens' first letters
    extra = only_a or only_b
    abbr = ib if only_a else ia
    if abbr and not (abbr <= {t[0] for t in extra}):
        return False
    return True
