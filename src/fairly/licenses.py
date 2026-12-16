"""License / rights normalization and the redistribution policy.

This module is the single copy of the license policy used by the FAIR Data
Innovations Hub pipelines (poster-repo-to-json, poster2json, envision-discovery).
It ships:

* :data:`LICENSES`, a :class:`fairly.controlled.ControlledVocabulary` over SPDX /
  Creative Commons ids. The same license shows up as ``CC-BY-4.0``, ``CC BY 4.0``,
  ``cc-by-4.0`` and ``cc-by``; they must all resolve to one id, while
  ``CC-BY-SA-4.0`` and ``CC-BY-NC-4.0`` must stay distinct, which embedding
  clustering cannot guarantee.
* :func:`normalize`, the vocabulary lookup plus a parser for spelled-out Creative
  Commons names and URLs, and a one-edit typo match.
* :func:`classify`, the allowed / blocked / unknown policy (does the license permit
  redistributing derivative works). Unknown is meant to be treated as blocked.
* :func:`rights_entry` and :func:`normalize_rights_list`, which turn messy rights
  values into clean DataCite ``rightsList`` entries (name, SPDX id, URLs) and drop
  junk that is not a license at all.

    from fairly.licenses import normalize, classify, rights_entry
    normalize("Creative Commons Attribution 4.0 International License")  # "CC-BY-4.0"
    classify("cc-by")                                                    # "allowed"
    classify("CC-BY-NC-ND-4.0")                                          # "blocked"
    rights_entry("cc-by-4.0")["rightsUri"]   # "https://creativecommons.org/licenses/by/4.0/"

Pass your own ``allowed`` / ``blocked`` sets to :func:`classify` for a stricter
policy (for example no NonCommercial licenses for model training data).
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from .controlled import ControlledVocabulary, fold_key

_CC_VERSIONS = ("4.0", "3.0", "2.5", "2.0", "1.0")
_CC_KINDS = ("BY", "BY-SA", "BY-NC", "BY-NC-SA", "BY-ND", "BY-NC-ND")

#: derivatives / redistribution permitted
ALLOWED = frozenset(
    ["CC0-1.0"]
    + [f"CC-{k}-{v}" for k in ("BY", "BY-SA", "BY-NC", "BY-NC-SA") for v in _CC_VERSIONS]
    + ["MIT", "Apache-2.0", "GPL-3.0", "GPL-2.0", "LGPL-3.0", "LGPL-2.1",
       "BSD-2-Clause", "BSD-3-Clause", "MPL-2.0", "ISC", "Unlicense",
       "other-open", "other-pd"]
)

#: no-derivatives / restrictive / undetermined
BLOCKED = frozenset(
    [f"CC-{k}-{v}" for k in ("BY-ND", "BY-NC-ND") for v in _CC_VERSIONS]
    + ["In Copyright", "All Rights Reserved", "Copyright not evaluated",
       "Copyright undetermined", "other-at", "other-closed", "other-nc", "other"]
)

#: vernacular / version-less / alternate spellings not reachable by folding a canonical
ALIASES = {
    "cc0": "CC0-1.0", "cczero": "CC0-1.0", "creativecommonszero": "CC0-1.0", "zero": "CC0-1.0",
    "cc010": "CC0-1.0", "publicdomaindedication": "CC0-1.0", "cc010universalpublicdomaindedication": "CC0-1.0", "creativecommonszerov10universal": "CC0-1.0",
    "publicdomain": "other-pd", "pd": "other-pd", "publicdomainmark": "other-pd",
    "ccby": "CC-BY-4.0", "ccbysa": "CC-BY-SA-4.0", "ccbync": "CC-BY-NC-4.0",
    "ccbyncsa": "CC-BY-NC-SA-4.0", "ccbynd": "CC-BY-ND-4.0", "ccbyncnd": "CC-BY-NC-ND-4.0",
    "apache2": "Apache-2.0", "apache20": "Apache-2.0", "apachelicense20": "Apache-2.0",
    "apachelicenseversion20": "Apache-2.0", "asl20": "Apache-2.0",
    "gpl": "GPL-3.0", "gpl3": "GPL-3.0", "gplv3": "GPL-3.0", "gnugplv3": "GPL-3.0",
    "gpl30only": "GPL-3.0", "gpl3orlater": "GPL-3.0", "gpl30orlater": "GPL-3.0", "gplv3orlater": "GPL-3.0",
    "gpl2": "GPL-2.0", "gplv2": "GPL-2.0", "gpl20only": "GPL-2.0", "gpl20orlater": "GPL-2.0",
    "lgpl3": "LGPL-3.0", "lgplv3": "LGPL-3.0", "lgpl30only": "LGPL-3.0", "lgpl30orlater": "LGPL-3.0",
    "gnugeneralpubliclicensev30": "GPL-3.0", "gnugeneralpubliclicensev20": "GPL-2.0",
    "gnulessergeneralpubliclicensev30": "LGPL-3.0", "gnulessergeneralpubliclicensev21": "LGPL-2.1",
    "lgpl21only": "LGPL-2.1", "lgpl21orlater": "LGPL-2.1",
    "mitlicense": "MIT", "themitlicense": "MIT",
    "bsd": "BSD-3-Clause", "bsd3": "BSD-3-Clause", "bsd3clauselicense": "BSD-3-Clause",
    "newbsdlicense": "BSD-3-Clause", "revisedbsdlicense": "BSD-3-Clause",
    "bsd2": "BSD-2-Clause", "simplifiedbsdlicense": "BSD-2-Clause",
    "mpl20": "MPL-2.0", "mozillapubliclicense20": "MPL-2.0", "theunlicense": "Unlicense",
    "allrightsreserved": "In Copyright", "copyright": "In Copyright",
    "otheropen": "other-open", "otherpublicdomain": "other-pd", "otherattribution": "other-at",
    "othernoncommercial": "other-nc", "othernotopen": "other-closed",
}

#: A ControlledVocabulary over all known license ids.
LICENSES = ControlledVocabulary(sorted(ALLOWED) + sorted(BLOCKED), ALIASES)

# --- display names and URLs -------------------------------------------------

_CC_WORDS = {"BY": "Attribution", "NC": "NonCommercial", "SA": "ShareAlike"}
_CC_SUFFIX = {"4.0": "International", "3.0": "Unported", "2.5": "Generic",
              "2.0": "Generic", "1.0": "Generic"}

_OTHER_INFO = {
    "CC0-1.0": ("Creative Commons Zero v1.0 Universal",
                "https://creativecommons.org/publicdomain/zero/1.0/"),
    "MIT": ("MIT License", "https://opensource.org/licenses/MIT"),
    "Apache-2.0": ("Apache License 2.0", "https://www.apache.org/licenses/LICENSE-2.0"),
    "GPL-3.0": ("GNU General Public License v3.0", "https://www.gnu.org/licenses/gpl-3.0.html"),
    "GPL-2.0": ("GNU General Public License v2.0", "https://www.gnu.org/licenses/gpl-2.0.html"),
    "LGPL-3.0": ("GNU Lesser General Public License v3.0", "https://www.gnu.org/licenses/lgpl-3.0.html"),
    "LGPL-2.1": ("GNU Lesser General Public License v2.1", "https://www.gnu.org/licenses/lgpl-2.1.html"),
    "BSD-2-Clause": ('BSD 2-Clause "Simplified" License', "https://opensource.org/licenses/BSD-2-Clause"),
    "BSD-3-Clause": ('BSD 3-Clause "New" or "Revised" License', "https://opensource.org/licenses/BSD-3-Clause"),
    "MPL-2.0": ("Mozilla Public License 2.0", "https://www.mozilla.org/MPL/2.0/"),
    "ISC": ("ISC License", "https://opensource.org/licenses/ISC"),
    "Unlicense": ("The Unlicense", "https://unlicense.org/"),
    # not SPDX licenses: rights statements and Zenodo's own categories
    "In Copyright": ("In Copyright", "http://rightsstatements.org/vocab/InC/1.0/"),
    "All Rights Reserved": ("In Copyright", "http://rightsstatements.org/vocab/InC/1.0/"),
    "Copyright not evaluated": ("Copyright Not Evaluated", "http://rightsstatements.org/vocab/CNE/1.0/"),
    "Copyright undetermined": ("Copyright Undetermined", "http://rightsstatements.org/vocab/UND/1.0/"),
    "other-open": ("Other (Open)", None),
    "other-pd": ("Other (Public Domain)", None),
    "other-at": ("Other (Attribution)", None),
    "other-nc": ("Other (Non-Commercial)", None),
    "other-closed": ("Other (Not Open)", None),
    "other": ("Other", None),
}

#: ids that are real SPDX license identifiers (get ``rightsIdentifierScheme: SPDX``)
SPDX_IDS = frozenset(
    i for i in list(ALLOWED) + list(BLOCKED)
    if i.startswith("CC") or i in _OTHER_INFO and _OTHER_INFO[i][1] and "rightsstatements" not in _OTHER_INFO[i][1]
)

SPDX_SCHEME_URI = "https://spdx.org/licenses/"


def _cc_info(canon: str):
    m = re.fullmatch(r"CC-([A-Z-]+)-(\d\.\d)", canon)
    if not m:
        return None
    elems, ver = m.group(1).split("-"), m.group(2)
    words = [_CC_WORDS.get(e) or ("NoDerivatives" if ver == "4.0" else "NoDerivs") for e in elems]
    name = f"Creative Commons {'-'.join(words)} {ver} {_CC_SUFFIX[ver]}"
    uri = f"https://creativecommons.org/licenses/{'-'.join(elems).lower()}/{ver}/"
    return name, uri


def license_info(canon: str) -> Optional[Dict[str, Optional[str]]]:
    """Display name and URL for a canonical id, or None if the id is unknown."""
    info = _cc_info(canon) if canon.startswith("CC-") else _OTHER_INFO.get(canon)
    if not info:
        return None
    return {"id": canon, "name": info[0], "uri": info[1], "spdx": canon in SPDX_IDS}


# --- normalization ----------------------------------------------------------

_CC_URI_RE = re.compile(r"creativecommons\.org/(licenses|publicdomain)/([a-z0-9-]+)(?:/(\d\.\d))?", re.I)
_SPDX_URI_RE = re.compile(r"(?:spdx\.org/licenses|opensource\.org/licenses?)/([A-Za-z0-9.+-]+?)(?:\.html|\.php)?/?$", re.I)
_CC_VER_RE = re.compile(r"(\d)(\d)")

# words for the license elements in the spelled-out names repositories emit,
# English and the German forms DataCite carries ("Namensnennung 4.0 International")
_ATTRIBUTION = ("attribution", "namensnennung")
_NONCOMMERCIAL = ("noncommercial", "nichtkommerziell")
_NODERIV = ("noderiv", "keinebearbeitung")
_SHAREALIKE = ("sharealike", "weitergabeuntergleichenbedingungen")


def _cc_from_display(k: str) -> Optional[str]:
    """Canonical CC id from a folded spelled-out name, e.g.
    'creativecommonsattributionnoncommercial40international' -> 'CC-BY-NC-4.0'.
    Handles the jurisdiction-named forms repositories emit ('... 3.0 Germany') and
    whole sentences ('This work is licensed under a Creative Commons ... License')."""
    if "creativecommons" not in k and not (
            k.startswith(_ATTRIBUTION) and re.search(r"\d(international|unported|generic)", k)):
        return None
    if "zero" in k or "cc0" in k:
        return "CC0-1.0"
    if not any(w in k for w in _ATTRIBUTION):
        return None
    elems = ["BY"]
    if any(w in k for w in _NONCOMMERCIAL):
        elems.append("NC")
    if any(w in k for w in _NODERIV):
        elems.append("ND")
    if any(w in k for w in _SHAREALIKE):
        elems.append("SA")
    if "ND" in elems and "SA" in elems:
        return None                                   # not a real license
    m = _CC_VER_RE.search(k)
    ver = f"{m.group(1)}.{m.group(2)}" if m else "4.0"
    if ver not in _CC_VERSIONS:
        return None
    return "CC-" + "-".join(elems) + "-" + ver


def license_from_uri(uri) -> Optional[str]:
    """Canonical id from a creativecommons.org, spdx.org or opensource.org URL, or None.
    The URL path is the most reliable license signal a DataCite deposit carries (many
    drop rightsIdentifier and give only a jurisdiction-named display string + URL)."""
    if not isinstance(uri, str):
        return None
    m = _CC_URI_RE.search(uri)
    if m:
        kind, code, ver = m.group(1).lower(), m.group(2).lower(), m.group(3) or None
        if kind == "publicdomain":
            if code in ("zero", "cc0"):
                return "CC0-1.0"
            return "other-pd" if code == "mark" else None
        elems = code.split("-")
        if not elems or elems[0] != "by" or any(e not in ("by", "nc", "nd", "sa") for e in elems):
            return None
        canon = "CC-" + "-".join(e.upper() for e in elems) + "-" + (ver or "4.0")
        return LICENSES.normalize(canon)
    m = _SPDX_URI_RE.search(uri.strip())
    if m:
        return LICENSES.normalize(m.group(1))
    return None


def _alpha(k: str) -> str:
    return re.sub(r"[^a-z]", "", k)


def _digits(k: str) -> str:
    return re.sub(r"[^0-9]", "", k)


def _within_one_edit(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]


_TYPO_KEYS = [(_alpha(k), _digits(k), canon)
              for k, canon in list(LICENSES._by_key.items()) + list(LICENSES._aliases.items())]


def _typo_match(k: str) -> Optional[str]:
    """One-edit typo in the letters, same version digits, one candidate only
    ('CC-BY-4.O' style slips). Never crosses a version number."""
    alpha, digits = _alpha(k), _digits(k)
    if len(alpha) < 4:
        return None
    hits = {canon for a, d, canon in _TYPO_KEYS if d == digits and _within_one_edit(alpha, a)}
    return hits.pop() if len(hits) == 1 else None


def normalize(value) -> Optional[str]:
    """Canonical license id for a free-form value, or None if it is not a license.

    Tries, in order: the controlled vocabulary (fold + aliases + region suffix), a
    license URL, a spelled-out Creative Commons name, and a one-edit typo match."""
    if not isinstance(value, str) or not value.strip():
        return None
    canon = LICENSES.normalize(value)
    if canon is not None:
        return canon
    canon = license_from_uri(value)
    if canon is not None:
        return canon
    for inner in re.findall(r"\(([^()]{2,40})\)", value):   # "... (CC BY 4.0)"
        canon = LICENSES.normalize(inner)
        if canon is not None:
            return canon
    k = fold_key(value)
    canon = _cc_from_display(k)
    if canon is not None:
        return LICENSES.normalize(canon) or canon
    return _typo_match(k)


def _entry_license(entry) -> Optional[str]:
    if isinstance(entry, dict):
        return (normalize(entry.get("rightsIdentifier") or "")
                or license_from_uri(entry.get("rightsUri") or entry.get("rightsURI") or "")
                or normalize(entry.get("rights") or entry.get("rightsName") or ""))
    return normalize(entry)


_ND_KEY_RE = re.compile(r"ccby(nc)?nd|noderiv|keinebearbeitung")


def _says_no_derivatives(entry) -> bool:
    vals = entry.values() if isinstance(entry, dict) else [entry]
    return any(isinstance(v, str) and _ND_KEY_RE.search(fold_key(v)) for v in vals)


def classify(value, allowed: Iterable[str] = ALLOWED, blocked: Iterable[str] = BLOCKED) -> str:
    """Classify a license value as ``'allowed'`` / ``'blocked'`` / ``'unknown'``.

    ``value`` is a string, a rights dict (``rightsIdentifier`` / ``rightsUri`` /
    ``rights`` / ``rightsName``) or a list of either. Any single allowed entry wins
    (dual licensing), except that an entry whose text says no-derivatives is never
    allowed, whatever it resolved to. Empty input is ``blocked``; nothing resolved is
    ``unknown``, which callers should treat as blocked (default-deny)."""
    if not value:
        return "blocked"
    allowed, blocked = frozenset(allowed), frozenset(blocked)
    entries = value if isinstance(value, list) else [value]
    has_blocked = False
    for e in entries:
        canon = _entry_license(e)
        if canon is None:
            if _says_no_derivatives(e):
                has_blocked = True
            continue
        if canon in allowed and "-ND-" not in canon and not _says_no_derivatives(e):
            return "allowed"
        if canon in blocked or "-ND-" in canon or _says_no_derivatives(e):
            has_blocked = True
    return "blocked" if has_blocked else "unknown"


# --- rightsList cleaning ----------------------------------------------------

_JUNK_RE = re.compile(
    r"^(licen[cs]e|rights|copyright|null|none|n/?a|not specified|unspecified|unknown|"
    r"no licen[cs]e( available| specified)?|creative commons( licen[cs]e)?|open access|"
    r"see (the )?(licen[cs]e|readme))\.?$"
    r"|^https?://(?!(\w+\.)?(creativecommons\.org|spdx\.org|opensource\.org|rightsstatements\.org|gnu\.org|apache\.org|mozilla\.org|unlicense\.org))"
    r"|^[\w.%+-]+@[\w.-]+\.[a-z]{2,}$"
    r"|has received funding|is (funded|supported) by|grant agreement|based upon work supported by",
    re.I,
)


def is_rights_junk(text, extra_patterns: Iterable = ()) -> bool:
    """True when a rights value is not a license at all: empty, a placeholder
    ('No license available', 'unknown'), a non-license URL, an email address,
    funding acknowledgement text, or over 200 characters. ``extra_patterns`` adds
    compiled regexes for a source's own boilerplate."""
    if not isinstance(text, str) or not text.strip():
        return True
    text = text.strip()
    if len(text) > 200 and normalize(text) is None:
        return True
    if _JUNK_RE.search(text):
        return True
    return any(p.search(text) for p in extra_patterns)


def rights_entry(value, uri: Optional[str] = None) -> Optional[Dict[str, str]]:
    """A clean DataCite rights entry for a license value, or None if unrecognized.

    SPDX licenses get ``rights`` (display name), ``rightsUri``, ``rightsIdentifier``,
    ``rightsIdentifierScheme: SPDX`` and ``schemeUri``; rights statements and Zenodo
    categories get the name and, where one exists, the URL. ``uri`` is the deposit's
    own license URL, kept when it is given."""
    canon = _entry_license(value) if isinstance(value, dict) else (normalize(value) or license_from_uri(uri))
    if canon is None:
        return None
    info = license_info(canon)
    if info is None:
        return None
    out = {"rights": info["name"]}
    if uri and isinstance(uri, str) and uri.strip().startswith("http"):
        out["rightsUri"] = uri.strip()
    elif info["uri"]:
        out["rightsUri"] = info["uri"]
    if info["spdx"]:
        out["rightsIdentifier"] = canon
        out["rightsIdentifierScheme"] = "SPDX"
        out["schemeUri"] = SPDX_SCHEME_URI
    elif canon.startswith("other"):
        out["rightsIdentifier"] = canon      # Zenodo's own license categories
    return out


def normalize_rights_entry(entry) -> Optional[dict]:
    """Normalize one rightsList entry (dict or string).

    A recognized license becomes a clean :func:`rights_entry` (the deposit's own
    ``rightsUri`` and ``lang`` are kept). An unrecognized entry is returned
    unchanged, unless it is junk (:func:`is_rights_junk`), which gives None."""
    if isinstance(entry, str):
        entry = {"rights": entry.strip()} if entry.strip() else None
    if not isinstance(entry, dict):
        return None
    canon = _entry_license(entry)
    if canon is None:
        texts = [v for k, v in entry.items() if k != "lang" and isinstance(v, str) and v.strip()]
        if not texts or all(is_rights_junk(t) for t in texts):
            return None
        return dict(entry)
    deposit_uri = entry.get("rightsUri") or entry.get("rightsURI")
    if deposit_uri and license_from_uri(deposit_uri) not in (None, canon):
        deposit_uri = None                    # a URL for some other license: use ours
    if deposit_uri and not license_from_uri(deposit_uri):
        deposit_uri = None                    # not a license URL at all
    out = rights_entry(canon, uri=deposit_uri)
    if entry.get("lang"):
        out["lang"] = entry["lang"]
    return out


def normalize_rights_list(rights_list) -> list:
    """Clean a whole rightsList: normalize each entry, drop junk, and drop repeats of
    the same license. A bare string or a single dict is accepted too."""
    if rights_list is None:
        return []
    if isinstance(rights_list, (str, dict)):
        rights_list = [rights_list]
    if not isinstance(rights_list, list):
        return []
    out: List[dict] = []
    seen = set()
    for raw in rights_list:
        e = normalize_rights_entry(raw)
        if e is None:
            continue
        key = e.get("rightsIdentifier") or fold_key(e.get("rights") or e.get("rightsName") or "")
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out
