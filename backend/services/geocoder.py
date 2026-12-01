"""
Strict geocoding for India.

Two rules keep results honest:
1. Coordinates only ever come from map data, and the matched place must contain the words
   that were searched for. "No result" is better than a confident wrong one.
2. The LLM never supplies coordinates (it guesses them). It only suggests better search
   text, which the map data then has to confirm.
"""
import asyncio
import json
import math
import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

import httpx

from services.ai_client import generate_llm_text

PHOTON_URL = "https://photon.komoot.io/api/"
# Used only for searches a person submits, never for autocomplete (see its usage policy).
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
INDIA_BBOX = "68.1,6.5,97.4,35.7"
HTTP_HEADERS = {"User-Agent": "griha-ai-locations/1.0"}

MAX_COMMUTE_KM = 120
# A building matched farther than this from its locality is a different place with the same name.
MAX_BUILDING_OFFSET_KM = 6

# Tried in order: any one model can be overloaded or out of quota.
AI_MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3.5-flash")
AI_TIMEOUT_SECONDS = 10

# Words that say nothing about which place is meant.
FILLER_WORDS = {
    "a", "an", "and", "at", "the", "of", "in", "on", "to", "near", "nearby", "opp", "opposite",
    "behind", "beside", "next", "my", "our", "office", "work", "workplace", "home", "india",
}
SPELLINGS = {
    "center": "centre", "rd": "road", "stn": "station", "bangalore": "bengaluru",
    "gurgaon": "gurugram", "intl": "international", "bldg": "building", "soc": "society",
}

# On their own these name a kind of place, not a particular one.
GENERIC_WORDS = {
    "house", "flat", "apartment", "building", "tower", "company", "place", "shop", "station",
    "mall", "hospital", "school", "college", "park", "gym", "market", "road",
}
# Results that are roads only count when the person asked for a road.
STREET_WORDS = {"road", "marg", "street", "lane", "highway", "expressway", "flyover", "link", "connector", "chowk", "naka"}
ABBREVIATIONS = {"bkc": "Bandra Kurla Complex", "csmt": "Chhatrapati Shivaji Maharaj Terminus"}

CACHE_MAX_ENTRIES = 1000
_cache: dict = {}


class MapUnavailable(Exception):
    """No map server answered, so we can't say whether the place exists."""


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str
    matched_by: str = "map"  # "map", or "ai" when the LLM had to rephrase the search


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance in meters."""
    radius_km = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return radius_km * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)) * 1000


# ----------------------------------------------------------------------
# Matching
# ----------------------------------------------------------------------

def _words(text: str) -> List[str]:
    return [SPELLINGS.get(w, w) for w in re.findall(r"[a-z0-9]+", (text or "").lower())]


def search_words(query: str) -> List[str]:
    """The words a result must contain."""
    return [w for w in dict.fromkeys(_words(query)) if w not in FILLER_WORDS]


def is_specific(query: str, city: Optional[str] = None) -> bool:
    """False for text like "my office", "mall" or just the city name."""
    return bool(set(search_words(query)) - GENERIC_WORDS - set(_words(city or "")))


def _word_matches(word: str, candidates: List[str]) -> bool:
    for other in candidates:
        if word == other:
            return True
        # Short words and numbers must be exact: "tcs" is not "tc", sector 6 is not sector 62.
        if word.isdigit() or len(word) < 4:
            continue
        if other.startswith(word) or (len(word) >= 5 and SequenceMatcher(None, word, other).ratio() >= 0.84):
            return True
    return False


def match_score(query: str, name: str, context: str) -> Optional[Tuple[float, float]]:
    """
    None unless every searched word appears in the result and at least one is in its name.
    Otherwise (share of query found in the name, share of the name that was asked for).
    In "Chembur, Mumbai" the thing being named is "Chembur"; later parts only say where it is.
    """
    wanted = search_words(query)
    name_words = _words(name)
    if not wanted or not name_words:
        return None
    all_words = name_words + _words(context)
    if not all(_word_matches(w, all_words) for w in wanted):
        return None
    if not any(_word_matches(w, name_words) for w in wanted):
        return None
    subject = search_words(query.split(",")[0]) or wanted
    in_name = [w for w in subject if _word_matches(w, name_words)]
    asked_for = sum(1 for n in name_words if any(_word_matches(w, [n]) for w in subject))
    return len(in_name) / len(subject), asked_for / len(name_words)


def _best(query: str, candidates: list, near: Optional[Tuple[float, float]], max_km: float) -> Optional[Place]:
    """
    candidates: (lat, lon, name, context, label, (category, type)), in the provider's relevance order.
    Best name match first; among equals, a named area beats a building or stop that shares its name.
    """
    wanted = set(search_words(query))
    ranked = []
    for order, (lat, lon, name, context, label, (category, kind)) in enumerate(candidates):
        if category == "highway" and not wanted & STREET_WORDS:
            continue
        # A train station is often mapped under the area's name alone ("Andheri").
        is_train_station = kind == "train_station" or (category == "railway" and kind in {"station", "stop", "halt"})
        if is_train_station and "station" in wanted and "station" not in _words(name):
            name = f"{name} station"
        score = match_score(query, name, context)
        if not score:
            continue
        if near and haversine(near[0], near[1], lat, lon) / 1000 > max_km:
            continue
        rank = (-round(score[0], 2), -round(score[1], 2), 0 if category == "place" else 1, order)
        ranked.append((rank, Place(lat, lon, label)))
    return min(ranked, key=lambda r: r[0])[1] if ranked else None


def _label(*parts: Optional[str]) -> str:
    return ", ".join(dict.fromkeys(p for p in parts if p))


# ----------------------------------------------------------------------
# Providers
# ----------------------------------------------------------------------

async def _photon(query: str, near: Optional[Tuple[float, float]]) -> list:
    params = {"q": query, "limit": 15, "bbox": INDIA_BBOX, "lang": "en"}
    if near:
        params["lat"], params["lon"] = near
    async with httpx.AsyncClient(timeout=8.0, headers=HTTP_HEADERS) as client:
        response = await client.get(PHOTON_URL, params=params)
        response.raise_for_status()
        features = response.json().get("features") or []

    candidates = []
    for feature in features:
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        p = feature.get("properties") or {}
        if len(coords) < 2 or not p.get("name") or p.get("countrycode") != "IN":
            continue
        context = " ".join(
            str(p.get(k) or "")
            for k in ("street", "district", "locality", "city", "county", "state", "osm_key", "osm_value")
        )
        label = _label(p["name"], p.get("district") or p.get("locality"), p.get("city") or p.get("county"))
        kind = (p.get("osm_key"), p.get("osm_value"))
        candidates.append((float(coords[1]), float(coords[0]), p["name"], context, label, kind))
    return candidates


async def _nominatim(query: str) -> list:
    params = {"q": query, "format": "jsonv2", "limit": 8, "countrycodes": "in"}
    async with httpx.AsyncClient(timeout=6.0, headers=HTTP_HEADERS) as client:
        response = await client.get(NOMINATIM_URL, params=params)
        response.raise_for_status()
        results = response.json()

    candidates = []
    for item in results:
        display = item.get("display_name") or ""
        name = item.get("name") or display.split(",")[0]
        context = f"{display} {item.get('category', '')} {item.get('type', '')}"
        label = _label(name, *[part.strip() for part in display.split(",")[1:3]])
        kind = (item.get("category"), item.get("type"))
        candidates.append((float(item["lat"]), float(item["lon"]), name, context, label, kind))
    return candidates


async def find_place(
    query: str, near: Optional[Tuple[float, float]] = None, max_km: float = MAX_COMMUTE_KM
) -> Optional[Place]:
    """Look a place up in map data. Returns None if nothing really matches."""
    query = " ".join((query or "").split())
    query = re.sub(r"[A-Za-z]+", lambda m: ABBREVIATIONS.get(m.group().lower(), m.group()), query)
    if not search_words(query):
        return None

    key = (query.lower(), tuple(round(v, 2) for v in near) if near else None, max_km)
    if key in _cache:
        return _cache[key]

    # Filler words ("my office near ...") confuse the search engines.
    plain = " ".join(search_words(query))
    attempts = [lambda: _photon(query, near)]
    if plain != query.lower():
        attempts.append(lambda: _photon(plain, near))
    attempts.append(lambda: _nominatim(query))

    answered = False
    for attempt in attempts:
        try:
            candidates = await attempt()
        except Exception as exc:
            print(f"  [geocoder] Map search failed for {query!r}: {exc!r}")
            continue
        answered = True
        place = _best(query, candidates, near, max_km)
        if place:
            if len(_cache) >= CACHE_MAX_ENTRIES:
                _cache.clear()
            _cache[key] = place
            return place
    if not answered:
        raise MapUnavailable()
    return None


async def find_place_fast(
    query: str, near: Optional[Tuple[float, float]] = None, max_km: float = MAX_COMMUTE_KM
) -> Optional[Place]:
    """
    Like find_place, but asks both map services at once and takes the first real match, since
    either one can be many seconds slower than the other. For one-off lookups only.
    """
    query = " ".join((query or "").split())
    if not search_words(query):
        return None
    key = (query.lower(), tuple(round(v, 2) for v in near) if near else None, max_km)
    if key in _cache:
        return _cache[key]

    tasks = [asyncio.create_task(_photon(query, near)), asyncio.create_task(_nominatim(query))]
    answered = False
    try:
        for next_done in asyncio.as_completed(tasks):
            try:
                candidates = await next_done
            except Exception as exc:
                print(f"  [geocoder] Map search failed for {query!r}: {exc!r}")
                continue
            answered = True
            place = _best(query, candidates, near, max_km)
            if place:
                if len(_cache) >= CACHE_MAX_ENTRIES:
                    _cache.clear()
                _cache[key] = place
                return place
    finally:
        for task in tasks:
            task.cancel()
    if not answered:
        raise MapUnavailable()
    return None


async def _ai_search_queries(query: str, city: Optional[str]) -> List[str]:
    prompt = (
        "A person in India typed a commute destination that a map search could not find.\n"
        f"Typed: {json.dumps(query)}\n"
        f"Their home city: {json.dumps(city or 'unknown')}\n"
        "Suggest up to 3 search strings for OpenStreetMap that refer to the SAME place: fix spelling, "
        "expand abbreviations, or give the place's current official name followed by its locality. "
        "Do not substitute a different or merely nearby place, and do not give just a city. "
        "Do not give coordinates. If you do not recognise it, return an empty list.\n"
        'Respond only with JSON: {"queries": ["..."]}'
    )
    for model in AI_MODELS:
        try:
            raw = await asyncio.wait_for(
                generate_llm_text(prompt, format_json=True, gemini_model=model), AI_TIMEOUT_SECONDS
            )
            parsed = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            return [q.strip() for q in parsed.get("queries", []) if isinstance(q, str) and q.strip()][:3]
        except Exception as exc:
            print(f"  [geocoder] AI search help failed with {model}: {type(exc).__name__}: {str(exc)[:150]}")
    return []


async def find_destination(query: str, near: Tuple[float, float], city: Optional[str]) -> Optional[Place]:
    """What the person typed, searched near their home, with the LLM as a last resort."""
    if not is_specific(query):
        return None

    place = await find_place(query, near=near)
    if not place and city and city.lower() not in query.lower():
        place = await find_place(f"{query}, {city}", near=near)
    if place:
        return place

    for suggestion in await _ai_search_queries(query, city):
        if not is_specific(suggestion, city):
            continue
        place = await find_place(suggestion, near=near)
        if place:
            return replace(place, matched_by="ai")
    return None


async def find_property(
    name: Optional[str], locality: Optional[str], city: Optional[str], near: Optional[Tuple[float, float]] = None
) -> Tuple[Optional[Place], str]:
    """
    Returns (place, precision): "building" when the project itself is on the map,
    "locality" when only its area is. Never falls back to a city center.
    """
    area = None
    if locality and (not city or locality.lower() != city.lower()):
        area = await find_place(_label(locality, city), near=near)

    if name and name.lower() not in {(locality or "").lower(), (city or "").lower()}:
        building = await find_place(
            _label(name, city),
            near=(area.lat, area.lon) if area else near,
            max_km=MAX_BUILDING_OFFSET_KM if area else MAX_COMMUTE_KM,
        )
        if building:
            return building, "building"

    return area, "locality"
