import time
from typing import List, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/locations", tags=["Locations"])

# Photon is built for search-as-you-type. Nominatim's usage policy forbids autocomplete,
# so it is only used for one-off reverse geocoding.
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
PHOTON_REVERSE_URL = "https://photon.komoot.io/reverse"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "griha-ai-locations/1.0"
INDIA_BBOX = "68.1,6.5,97.4,35.7"
# Places people live in; skips shops, lakes, stations and the like.
PLACE_VALUES = {
    "city", "town", "village", "suburb", "neighbourhood", "quarter",
    "city_block", "borough", "district", "locality", "residential",
}

CACHE_TTL_SECONDS = 24 * 60 * 60
CACHE_MAX_ENTRIES = 1000
_cache: dict[str, tuple[float, List[str]]] = {}


def _format_location(item: dict) -> Optional[str]:
    address = item.get("address", {}) or {}
    locality = (
        address.get("suburb")
        or address.get("neighbourhood")
        or address.get("city_district")
        or address.get("town")
        or address.get("city")
        or address.get("village")
    )
    city = address.get("city") or address.get("town") or address.get("state_district") or address.get("state")

    if locality and city:
        return f"{locality}, {city}"
    if locality:
        return str(locality)
    if city:
        return str(city)

    display_name = item.get("display_name")
    if isinstance(display_name, str) and display_name.strip():
        parts = [part.strip() for part in display_name.split(",") if part.strip()]
        return ", ".join(parts[:2]) if parts else display_name.strip()

    return None


def _format_photon(feature: dict) -> Optional[str]:
    props = feature.get("properties", {}) or {}
    name = props.get("name")
    if not name or props.get("countrycode") != "IN" or props.get("osm_value") not in PLACE_VALUES:
        return None
    region = props.get("city") or props.get("county") or props.get("state")
    return f"{name}, {region}" if region and region != name else str(name)


@router.get("/autocomplete", response_model=List[str])
async def autocomplete_locations(q: str = Query(..., min_length=1, max_length=100)):
    """
    Returns location suggestions for the search query. An empty list means no live
    results; the frontend keeps showing its built-in matches.
    """
    key = q.strip().lower()
    if not key:
        return []

    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    try:
        params = {"q": q.strip(), "limit": 20, "bbox": INDIA_BBOX, "lang": "en"}
        async with httpx.AsyncClient(timeout=5.0, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(PHOTON_SEARCH_URL, params=params)
            response.raise_for_status()
            features = response.json().get("features", [])
    except Exception as exc:
        print(f"  [locations] Autocomplete lookup failed: {exc!r}")
        return []

    suggestions = list(dict.fromkeys(filter(None, (_format_photon(f) for f in features))))[:10]

    if len(_cache) >= CACHE_MAX_ENTRIES:
        _cache.clear()
    _cache[key] = (time.monotonic(), suggestions)
    return suggestions


@router.get("/reverse")
async def reverse_geocode_location(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
):
    """Returns a concise locality string for a latitude/longitude pair."""
    async with httpx.AsyncClient(timeout=5.0, headers={"User-Agent": USER_AGENT}, verify=True) as client:
        # Try Photon reverse first (works reliably on cloud servers without 629 blocks)
        try:
            resp = await client.get(PHOTON_REVERSE_URL, params={"lat": lat, "lon": lon, "lang": "en"})
            resp.raise_for_status()
            features = resp.json().get("features") or []
            if features:
                props = features[0].get("properties", {}) or {}
                locality = props.get("district") or props.get("suburb") or props.get("name") or props.get("locality")
                city = props.get("city") or props.get("county") or props.get("state")
                if locality and city and locality != city:
                    return {"location": f"{locality}, {city}"}
                if locality or city:
                    return {"location": str(locality or city)}
        except Exception:
            pass

        # Fallback to Nominatim reverse
        try:
            params = {
                "lat": lat,
                "lon": lon,
                "format": "jsonv2",
                "addressdetails": 1,
                "zoom": 14,
            }
            response = await client.get(NOMINATIM_REVERSE_URL, params=params)
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict):
                formatted = _format_location(payload)
                if formatted:
                    return {"location": formatted}
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Unable to resolve current location") from exc

    raise HTTPException(status_code=502, detail="Unable to resolve current location")
