"""License policy: normalization, classification and rightsList cleaning."""
import pytest

from fairly.licenses import (
    ALLOWED, BLOCKED, classify, is_rights_junk, license_from_uri, license_info,
    normalize, normalize_rights_entry, normalize_rights_list, rights_entry,
)


@pytest.mark.parametrize("value,expected", [
    ("CC BY 4.0", "CC-BY-4.0"),
    ("cc-by", "CC-BY-4.0"),
    ("CC-BY 4.0", "CC-BY-4.0"),
    ("cc-by-3.0-us", "CC-BY-3.0"),
    ("Creative Commons Attribution 4.0 International License", "CC-BY-4.0"),
    ("Attribution 4.0 International (CC BY 4.0)", "CC-BY-4.0"),
    ("Creative Commons Attribution 3.0 Germany", "CC-BY-3.0"),
    ("Creative Commons Namensnennung 4.0 International Lizenz (CC BY 4.0)", "CC-BY-4.0"),
    ("This work is licensed under a Creative Commons Attribution-NonCommercial-NoDerivatives "
     "4.0 International License.", "CC-BY-NC-ND-4.0"),
    ("Creative Commons Attribution-NoDerivs 3.0 Unported", "CC-BY-ND-3.0"),
    ("https://creativecommons.org/licenses/by-sa/3.0/de/", "CC-BY-SA-3.0"),
    ("https://creativecommons.org/publicdomain/zero/1.0/legalcode", "CC0-1.0"),
    ("https://spdx.org/licenses/MIT.html", "MIT"),
    ("https://opensource.org/licenses/BSD-3-Clause", "BSD-3-Clause"),
    ("CC0", "CC0-1.0"),
    ("Public Domain", "other-pd"),
    ("MIT License", "MIT"),
    ("Apache License Version 2.0", "Apache-2.0"),
    ("GPL-3.0-or-later", "GPL-3.0"),
    ("other-open", "other-open"),
    ("All rights reserved", "All Rights Reserved"),
    ("CC-BYY-4.0", "CC-BY-4.0"),           # one-letter slip
    ("CC-BY-4.1", None),                   # never crosses a version number
    ("Proprietary", None),
    ("No license available", None),
    ("", None),
    (None, None),
])
def test_normalize(value, expected):
    assert normalize(value) == expected


def test_similar_licenses_stay_distinct():
    assert normalize("CC BY SA 4.0") == "CC-BY-SA-4.0"
    assert normalize("CC BY NC 4.0") == "CC-BY-NC-4.0"
    assert normalize("CC-BYN-4.0") is None        # one edit from BY-NC and BY-ND: ambiguous


@pytest.mark.parametrize("value,expected", [
    ("cc-by", "allowed"),
    ("CC-BY-NC-SA-4.0", "allowed"),
    ("CC-BY-NC-ND-4.0", "blocked"),
    ("CC BY-ND 3.0", "blocked"),
    ("All Rights Reserved", "blocked"),
    ("mystery license", "unknown"),
    ("", "blocked"),
    (None, "blocked"),
    ([{"rights": "Proprietary"}, {"rightsUri": "https://creativecommons.org/licenses/by/4.0/"}], "allowed"),
    ([{"rightsIdentifier": "cc-by-4.0", "rights": "CC BY-ND, see readme"}], "blocked"),
    ([{"rights": "some text that says no derivatives cc-by-nd"}], "blocked"),
])
def test_classify(value, expected):
    assert classify(value) == expected


def test_classify_custom_policy():
    no_nc = {i for i in ALLOWED if "-NC" not in i}
    assert classify("CC-BY-NC-4.0", allowed=no_nc) == "unknown"
    assert classify("CC-BY-NC-4.0", allowed=no_nc, blocked=BLOCKED | {"CC-BY-NC-4.0"}) == "blocked"


def test_every_canonical_has_info_and_round_trips():
    for canon in ALLOWED | BLOCKED:
        info = license_info(canon)
        assert info and info["name"], canon
        assert normalize(canon) == canon
        if info["uri"] and "creativecommons" in info["uri"]:
            assert license_from_uri(info["uri"]) == canon


def test_cc_names_follow_creative_commons():
    assert license_info("CC-BY-NC-ND-4.0")["name"] == (
        "Creative Commons Attribution-NonCommercial-NoDerivatives 4.0 International")
    assert license_info("CC-BY-ND-3.0")["name"] == "Creative Commons Attribution-NoDerivs 3.0 Unported"
    assert license_info("CC-BY-2.5")["uri"] == "https://creativecommons.org/licenses/by/2.5/"


def test_rights_entry():
    assert rights_entry("cc-by-4.0") == {
        "rights": "Creative Commons Attribution 4.0 International",
        "rightsUri": "https://creativecommons.org/licenses/by/4.0/",
        "rightsIdentifier": "CC-BY-4.0",
        "rightsIdentifierScheme": "SPDX",
        "schemeUri": "https://spdx.org/licenses/",
    }
    assert rights_entry("All rights reserved") == {
        "rights": "In Copyright", "rightsUri": "http://rightsstatements.org/vocab/InC/1.0/"}
    assert rights_entry("other-open") == {"rights": "Other (Open)", "rightsIdentifier": "other-open"}
    assert rights_entry("Proprietary") is None
    assert rights_entry("MIT", uri="https://example.org/mine")["rightsUri"] == "https://example.org/mine"


def test_normalize_rights_entry_keeps_deposit_uri_and_lang():
    out = normalize_rights_entry({"rights": "CC BY 4.0", "lang": "en",
                                  "rightsUri": "https://creativecommons.org/licenses/by/4.0/legalcode"})
    assert out["rightsUri"] == "https://creativecommons.org/licenses/by/4.0/legalcode"
    assert out["lang"] == "en" and out["rightsIdentifier"] == "CC-BY-4.0"


def test_normalize_rights_entry_uri_wins_over_display_name():
    # DataCite often gives a jurisdiction name and the real license in the URL
    out = normalize_rights_entry({"rights": "Creative Commons license",
                                  "rightsUri": "http://creativecommons.org/licenses/by-nc/3.0/"})
    assert out["rightsIdentifier"] == "CC-BY-NC-3.0"


def test_normalize_rights_entry_unknown_and_junk():
    assert normalize_rights_entry({"rights": "Proprietary"}) == {"rights": "Proprietary"}
    assert normalize_rights_entry({"rights": "No license available"}) is None
    assert normalize_rights_entry("") is None


@pytest.mark.parametrize("text", [
    "", "unknown", "No license available", "license", "Creative Commons",
    "https://example.org/terms", "someone@example.org",
    "This project has received funding from the European Union", "x" * 201,
])
def test_is_rights_junk(text):
    assert is_rights_junk(text)


@pytest.mark.parametrize("text", ["Proprietary", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"])
def test_is_not_rights_junk(text):
    assert not is_rights_junk(text)


def test_normalize_rights_list_dedups_and_drops_junk():
    out = normalize_rights_list([
        "CC BY 4.0",
        {"rights": "Creative Commons Attribution 4.0 International"},
        "No license available",
        {"rights": "MIT"},
    ])
    assert [e["rightsIdentifier"] for e in out] == ["CC-BY-4.0", "MIT"]
    assert normalize_rights_list(None) == []
    assert normalize_rights_list("cc0")[0]["rightsIdentifier"] == "CC0-1.0"
