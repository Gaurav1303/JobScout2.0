import pytest

from jobscout.filters import in_locations, in_work_modes, work_mode
from jobscout.geo import is_placeless, location_matches, resolve_place

from .helpers import criteria, job, titles


@pytest.mark.parametrize("location", [
    "Pune, India", "Hyderabad, TS, IN", "Bengaluru, Karnataka, IND", "India - Hyderabad",
    "Bangalore - India (Office)", "Noida", "Bangalore", "Pune - Panchshil - India (Office)",
    "Remote - India", "Gurgaon, Haryana",
])
def test_india_locations_seen_live(location):
    assert location_matches(location, "India")


@pytest.mark.parametrize("location", [
    "Indianapolis, IN, US", "Mountain View, CA, US", "Seattle, Washington, USA", "Remote - US", "Dublin, Ireland",
    "Singapore", "Hsinchu, Hsinchu City, TW", "London, UK", "Boca Raton",
])
def test_non_india_locations(location):
    assert not location_matches(location, "India")


@pytest.mark.parametrize("location,place,expected", [
    ("Dublin, Ireland", "Ireland", True),                 # unknown-to-1.0 countries match by name
    ("Seattle, WA", "United States", True),               # a US city with no country
    ("Mountain View, CA", "Canada", False),               # CA is California here
    ("Toronto, ON, CAN", "Canada", True),
    ("Remote (can be anywhere in the US)", "Canada", False),
    ("Berlin, DE", "Germany", True),
    ("Remote - EU", "Germany", True),                     # a region the country belongs to
    ("Munich", "Germany", True),
    ("Bangalore", "Bengaluru", True),                     # city aliases both ways
    ("Bengaluru, KA", "Bangalore", True),
    ("Pune, India", "Bengaluru", False),
    ("Paris, France", "Europe", True),
    ("Tokyo, Japan", "Europe", False),
    ("Singapore", "APAC", True),
    ("Austin, TX", "Austin, Texas", True),
    ("Round Rock, TX", "Austin", False),
])
def test_countries_cities_and_regions(location, place, expected):
    assert location_matches(location, place) is expected


def test_resolve_place_kinds():
    assert resolve_place("USA").name == "united states"
    assert resolve_place("Bangalore").kind == "city"
    assert resolve_place("emea").name == "europe"
    assert resolve_place("Atlantis").kind == "other"


def test_keeps_any_matching_location_and_drops_unknown():
    multi = job("A", locations=("Seattle, WA, US", "Hyderabad, TS, IN"))
    us, none = job("B", locations=("Seattle, WA, US",)), job("C", locations=())
    kept, rejected = in_locations([multi, us, none], criteria(locations=["India"]))
    assert titles(kept) == ["A"]
    assert {r.reason for r in rejected} == {"no location listed", "'Seattle, WA, US' is not in India"}


def test_several_wanted_places():
    jobs = [job("A", locations=("Berlin, Germany",)), job("B", locations=("Pune, India",)), job("C", locations=("Lima, Peru",))]
    kept, _ = in_locations(jobs, criteria(locations=["India", "Berlin"]))
    assert titles(kept) == ["A", "B"]


def test_placeless_remote_passes_when_remote_is_accepted():
    remote = job("R", locations=("Remote",), remote=True)
    assert is_placeless("Remote") and not is_placeless("Remote - US")
    assert titles(in_locations([remote], criteria(locations=["India"]))[0]) == ["R"]
    assert in_locations([remote], criteria(locations=["India"], work_modes=["onsite"]))[0] == []


def test_remote_anywhere_keeps_remote_jobs_based_elsewhere():
    us_remote = job("R", locations=("Remote - US",), remote=True)
    assert in_locations([us_remote], criteria(locations=["India"]))[0] == []
    assert titles(in_locations([us_remote], criteria(locations=["India"], remote_anywhere=True))[0]) == ["R"]


def test_no_locations_means_anywhere():
    kept, rejected = in_locations([job(locations=())], criteria())
    assert len(kept) == 1 and rejected == []


def test_work_modes():
    remote = job("remote", locations=("Remote - India",), remote=True)
    hybrid = job("hybrid", locations=("Pune, India (Hybrid)",), remote=False)
    onsite = job("onsite", locations=("Pune, India",), remote=False)
    unknown = job("unknown", locations=("Pune, India",))
    assert [work_mode(j) for j in (remote, hybrid, onsite, unknown)] == ["remote", "hybrid", "onsite", None]
    kept, rejected = in_work_modes([remote, hybrid, onsite, unknown], criteria(work_modes=["remote", "hybrid"]))
    assert titles(kept) == ["remote", "hybrid", "unknown"]
    assert rejected[0].reason == "onsite, not remote, hybrid"
