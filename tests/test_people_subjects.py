"""Creator name checks and keyword splitting (shared with poster-repo-to-json)."""
import pytest

from fairly.people import creator_name_is_junk, is_placeholder, same_author, split_name_affiliation
from fairly.subjects import split_subject, subject_key


@pytest.mark.parametrize("name", [
    "", None, "n/a", "Unknown", "Lastname, Firstname", "someone@example.org",
    "https://orcid.org/0000-0002-1825-0097", "0000-0002-1825-0097", "et al.", "WP3 team", "M., A",
])
def test_junk_creator_names(name):
    assert creator_name_is_junk(name)


@pytest.mark.parametrize("name", ["Ng, Andrew", "Milani, Paolo", "李, 杰", "Попова, Анна", "EyeACT Consortium"])
def test_real_creator_names(name):
    assert not creator_name_is_junk(name)


@pytest.mark.parametrize("a,b", [
    ("Milani, Paolo", "Milani, P."),
    ("Milani Paolo", "paolo milani"),
    ("Fernández Vigo, José", "Fernandez Vigo, Jose"),
    ("Gina C. Smith", "Smith, Gina"),
])
def test_same_author(a, b):
    assert same_author(a, b)


@pytest.mark.parametrize("a,b", [
    ("Milani, Paolo", "Milani, Marco"),
    ("Smith, John", "Jones, John"),
])
def test_different_authors(a, b):
    assert not same_author(a, b)


def test_split_name_affiliation():
    assert split_name_affiliation("Jane Doe - University of Bologna") == ("Jane Doe", "University of Bologna")
    assert split_name_affiliation("Jean-Luc - Picard") == ("Jean-Luc - Picard", None)


def test_is_placeholder():
    assert is_placeholder(None) and is_placeholder("Not specified") and is_placeholder("n/a")
    assert not is_placeholder("Zenodo")


def test_split_subject():
    assert split_subject("Keywords: OCT; fundus, retina") == ["OCT", "fundus", "retina"]
    assert split_subject("Machine Learning") == ["Machine Learning"]
    assert split_subject("Chordata (phylum, animals)") == ["Chordata (phylum, animals)"]


def test_subject_key():
    assert subject_key("Computational  Biology") == subject_key("computational biology")
