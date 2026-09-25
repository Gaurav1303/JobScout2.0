"""Places: does a job's location text fall in a country, city or region the user wants?

Boards write locations every which way - "Pune, India", "Hyderabad, TS, IN",
"Bengaluru, Karnataka, IND", "India - Hyderabad", or a bare city like
"Noida". So a country matches on its name, its ISO codes, or one of its
major cities and states; a city on its name or an alias (Bangalore /
Bengaluru); a region (Europe, APAC) on any member country.

ISO codes only count as the *last* part of a location: "Hyderabad, TS, IN"
is India, but "Indianapolis, IN, US" is Indiana. Places not listed here
still match by name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

# name -> (ISO codes valid in last position, other names, cities/states)
_COUNTRIES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    "india": (("in", "ind"), ("bharat",), (
        "bengaluru", "bangalore", "hyderabad", "secunderabad", "pune", "mumbai", "navi mumbai", "bombay",
        "thane", "chennai", "madras", "gurugram", "gurgaon", "noida", "greater noida", "new delhi", "delhi",
        "kolkata", "calcutta", "ahmedabad", "kochi", "cochin", "thiruvananthapuram", "trivandrum", "jaipur",
        "indore", "coimbatore", "chandigarh", "mohali", "mysuru", "mysore", "vadodara", "nagpur",
        "bhubaneswar", "visakhapatnam", "vizag", "lucknow", "goa", "karnataka", "telangana",
        "maharashtra", "tamil nadu", "haryana", "uttar pradesh", "kerala", "gujarat",
        "west bengal", "andhra pradesh", "ncr",
    )),
    "united states": (("us", "usa"), ("united states of america", "u.s.", "u.s.a.", "america"), (
        "new york", "nyc", "san francisco", "bay area", "seattle", "austin", "boston", "chicago", "los angeles",
        "san jose", "sunnyvale", "mountain view", "palo alto", "menlo park", "cupertino", "redmond", "bellevue",
        "denver", "atlanta", "dallas", "houston", "miami", "washington dc", "washington, dc", "philadelphia",
        "pittsburgh", "portland", "san diego", "salt lake city", "raleigh", "nashville", "phoenix", "minneapolis",
        "detroit", "boca raton", "california", "texas", "florida", "massachusetts", "illinois", "georgia",
        "colorado", "virginia", "north carolina", "new jersey", "oregon", "arizona", "ohio", "michigan",
        "pennsylvania", "minnesota", "utah", "tennessee",
    )),
    "united kingdom": (("uk", "gb", "gbr"), ("great britain", "britain", "england", "scotland", "wales", "northern ireland"), (
        "london", "manchester", "edinburgh", "glasgow", "cambridge", "oxford", "bristol", "leeds", "belfast",
        "reading", "cardiff",
    )),
    "canada": (("can",), (), ("toronto", "vancouver", "montreal", "ottawa", "calgary", "waterloo", "edmonton",
                             "ontario", "british columbia", "quebec", "alberta")),
    "germany": (("de", "deu"), ("deutschland",), ("berlin", "munich", "münchen", "muenchen", "hamburg", "frankfurt",
                                                   "cologne", "köln", "stuttgart", "düsseldorf", "dusseldorf", "bavaria")),
    "ireland": (("ie", "irl"), ("eire",), ("dublin", "cork", "galway", "limerick")),
    "netherlands": (("nl", "nld"), ("the netherlands", "holland"), ("amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague")),
    "france": (("fr", "fra"), (), ("paris", "lyon", "toulouse", "grenoble", "sophia antipolis")),
    "spain": (("es", "esp"), ("españa",), ("madrid", "barcelona", "málaga", "malaga")),
    "portugal": (("pt", "prt"), (), ("lisbon", "lisboa", "porto")),
    "italy": (("it", "ita"), ("italia",), ("milan", "milano", "rome", "roma", "turin")),
    "switzerland": (("ch", "che"), ("schweiz", "suisse"), ("zurich", "zürich", "geneva", "genève", "lausanne", "basel")),
    "sweden": (("se", "swe"), ("sverige",), ("stockholm", "gothenburg", "malmö", "malmo")),
    "denmark": (("dk", "dnk"), (), ("copenhagen",)),
    "poland": (("pl", "pol"), ("polska",), ("warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław", "gdansk")),
    "singapore": (("sg", "sgp"), (), ()),
    "australia": (("au", "aus"), (), ("sydney", "melbourne", "brisbane", "canberra", "adelaide", "new south wales", "victoria")),
    "new zealand": (("nz", "nzl"), (), ("auckland", "wellington")),
    "japan": (("jp", "jpn"), (), ("tokyo", "osaka", "kyoto")),
    "china": (("cn", "chn"), (), ("beijing", "shanghai", "shenzhen", "hangzhou", "guangzhou")),
    "hong kong": (("hk", "hkg"), (), ()),
    "united arab emirates": (("ae", "are", "uae"), ("emirates",), ("dubai", "abu dhabi")),
    "israel": (("isr",), (), ("tel aviv", "haifa", "jerusalem", "herzliya")),
    "brazil": (("br", "bra"), ("brasil",), ("são paulo", "sao paulo", "rio de janeiro", "belo horizonte")),
    "mexico": (("mx", "mex"), ("méxico",), ("mexico city", "guadalajara", "monterrey")),
    "philippines": (("ph", "phl"), (), ("manila", "makati", "cebu", "taguig")),
    "malaysia": (("my", "mys"), (), ("kuala lumpur", "penang")),
    "indonesia": (("idn",), (), ("jakarta", "bandung")),
    "vietnam": (("vn", "vnm"), ("viet nam",), ("ho chi minh city", "hanoi", "saigon")),
}

#: Cities written more than one way; any spelling matches the others.
_CITY_ALIASES: tuple[tuple[str, ...], ...] = (
    ("bengaluru", "bangalore"), ("gurugram", "gurgaon"), ("mumbai", "bombay"), ("chennai", "madras"),
    ("kolkata", "calcutta"), ("delhi", "new delhi"), ("kochi", "cochin"), ("thiruvananthapuram", "trivandrum"),
    ("mysuru", "mysore"), ("visakhapatnam", "vizag"), ("new york", "nyc", "new york city"),
    ("san francisco", "sf", "bay area", "san francisco bay area"), ("munich", "münchen", "muenchen"),
    ("cologne", "köln"), ("düsseldorf", "dusseldorf"), ("zurich", "zürich"), ("geneva", "genève"),
    ("lisbon", "lisboa"), ("milan", "milano"), ("rome", "roma"), ("warsaw", "warszawa"), ("krakow", "kraków"),
    ("wroclaw", "wrocław"), ("malmö", "malmo"), ("são paulo", "sao paulo"), ("ho chi minh city", "saigon"),
    ("washington dc", "washington, dc", "washington d.c."), ("tel aviv", "tel aviv-yafo"),
)

_REGIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # region -> (other names, member countries)
    "europe": (("eu", "emea", "european union", "eea"), (
        "united kingdom", "ireland", "germany", "netherlands", "france", "spain", "portugal", "italy",
        "switzerland", "sweden", "denmark", "poland",
    )),
    "apac": (("asia pacific", "asia-pacific", "asia"), (
        "india", "singapore", "australia", "new zealand", "japan", "china", "hong kong", "philippines",
        "malaysia", "indonesia", "vietnam",
    )),
    "north america": (("americas", "amer"), ("united states", "canada", "mexico")),
    "latin america": (("latam", "south america"), ("brazil", "mexico")),
    "middle east": (("mena",), ("united arab emirates", "israel")),
}

#: Codes that only count in last position: "can" and "are" are also words.
_WORDLIKE_CODES = frozenset({"can", "are"})

#: Location text that names no place, only that the job is remote.
_PLACELESS = re.compile(r"^(?:\W|remote|anywhere|worldwide|global|virtual|distributed|work from home|wfh|flexible|home[- ]based)*$", re.I)
#: A remote job open everywhere.
_ANYWHERE = re.compile(r"\b(?:anywhere|worldwide|global)\b", re.I)


@dataclass(frozen=True, slots=True)
class Place:
    kind: str  # "country" | "city" | "region" | "other"
    name: str
    names: tuple[str, ...]
    codes: tuple[str, ...] = ()
    places: tuple[str, ...] = ()
    members: tuple[str, ...] = ()


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace(".", ". ").split()).replace(". ", ".").strip(" .,")


@lru_cache(maxsize=512)
def resolve_place(query: str) -> Place:
    """What the user typed ("India", "Bangalore", "Europe", "Austin, TX") as a Place."""
    key = _norm(query)
    for name, (codes, others, places) in _COUNTRIES.items():
        if key == name or key in others or key in codes:
            return Place("country", name, (name, *others), codes, places)
    for name, (others, members) in _REGIONS.items():
        if key == name or key in others:
            return Place("region", name, (name, *others), members=members)
    head = key.split(",")[0].strip()
    for group in _CITY_ALIASES:
        if head in group:
            return Place("city", head, group)
    if any(head in places for _, _, places in _COUNTRIES.values()):
        return Place("city", head, (head,))
    return Place("other", key, (head,) if head else ())


def _has(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def location_matches(location: str, wanted: str | Place) -> bool:
    """Whether one location string (a single place, as a board lists it) is in ``wanted``."""
    place = wanted if isinstance(wanted, Place) else resolve_place(wanted)
    text = (location or "").lower()
    if not text or not place.names:
        return False
    if place.kind == "region":
        if any(_has(text, n) for n in place.names):
            return True
        return any(location_matches(location, resolve_place(m)) for m in place.members)
    if any(_has(text, n) for n in place.names):
        return True
    if place.kind == "country":
        if any(_has(text, p) for p in place.places):
            return True
        # ISO code as the final component: "Hyderabad, TS, IN" / "Bengaluru, KA, IND".
        last = re.split(r"[,|/-]", text)[-1].strip()
        if last in place.codes:
            return True
        # Three-letter codes ("IND") are unambiguous anywhere in the text - except
        # the ones that are also English words.
        words = set(re.findall(r"[a-z]+", text))
        if any(code in words for code in place.codes if len(code) > 2 and code not in _WORDLIKE_CODES):
            return True
        # "Remote - EU" for a European country: a region the country belongs to.
        return any(any(_has(text, n) for n in (region, *others))
                   for region, (others, members) in _REGIONS.items() if place.name in members)
    return False


def is_placeless(location: str) -> bool:
    """"Remote", "Anywhere", "Worldwide" - text that names no place at all."""
    return bool(location.strip()) and _PLACELESS.match(location.strip()) is not None


def is_anywhere(location: str) -> bool:
    return _ANYWHERE.search(location or "") is not None


def known_place(query: str) -> bool:
    return resolve_place(query).kind != "other"
