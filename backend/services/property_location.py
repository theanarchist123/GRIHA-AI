"""
Where a property goes on the map.

Free map services can take many seconds, so each lookup has a time limit and a good
result is saved on the property: it is only ever looked up once.
"""
import asyncio
from typing import Optional, Tuple

from database.models.property import Property
from services.geocoder import MAX_BUILDING_OFFSET_KM, MAX_COMMUTE_KM, Place, find_place_fast
from services.neighbourhood_chat_agent import CITY_FALLBACK_COORDS, NeighbourhoodChatAgent

AREA_TIMEOUT_SECONDS = 6
BUILDING_TIMEOUT_SECONDS = 7


async def _lookup(query: str, timeout: float, **kwargs) -> Tuple[bool, Optional[Place]]:
    """(completed, place). Not completed means the map services were too slow or down."""
    try:
        return True, await asyncio.wait_for(find_place_fast(query, **kwargs), timeout)
    except Exception as exc:
        print(f"  [location] Lookup incomplete for {query!r}: {type(exc).__name__}")
        return False, None


def _name_of(prop: Property) -> Optional[str]:
    parts = NeighbourhoodChatAgent._clean_address_for_geocoding(prop.address or "").split(",")
    name = parts[0].strip()
    taken = {(prop.locality or "").lower(), (prop.city or "").lower(), ""}
    return None if name.lower() in taken else name


async def _find(prop: Property) -> Tuple[Optional[Place], str, bool]:
    """Returns (place, precision, worth_saving)."""
    city = prop.city or ""
    city_center = CITY_FALLBACK_COORDS.get(city.lower())

    area = None
    if prop.locality and prop.locality.lower() != city.lower():
        _, area = await _lookup(f"{prop.locality}, {city}", AREA_TIMEOUT_SECONDS, near=city_center)

    name = _name_of(prop)
    searched_building = True
    if name:
        searched_building, building = await _lookup(
            f"{name}, {city}",
            BUILDING_TIMEOUT_SECONDS,
            near=(area.lat, area.lon) if area else city_center,
            max_km=MAX_BUILDING_OFFSET_KM if area else MAX_COMMUTE_KM,
        )
        if building:
            return building, "building", True

    # Don't save an area-only pin if a slow server stopped the building search; try again next time.
    return area, "locality", bool(area) and searched_building


async def property_center(prop: Property) -> dict:
    """{lat, lng, address, precision}, where precision is "building", "locality" or "city"."""
    address = prop.address or f"{prop.locality}, {prop.city}"

    if prop.map_lat is not None and prop.map_lng is not None:
        # Ignore the saved pin if the listing's address has changed since.
        if prop.map_address == address:
            return {"lat": prop.map_lat, "lng": prop.map_lng, "address": address, "precision": prop.map_precision}

    place, precision, worth_saving = await _find(prop)
    if not place:
        lat, lng = NeighbourhoodChatAgent._resolve_city_fallback(address, prop.city)
        return {"lat": lat, "lng": lng, "address": address, "precision": "city"}

    if worth_saving:
        try:
            await prop.set({
                "map_lat": place.lat, "map_lng": place.lon,
                "map_precision": precision, "map_address": address,
            })
        except Exception as exc:
            print(f"  [location] Could not save coordinates: {exc!r}")
    return {"lat": place.lat, "lng": place.lon, "address": address, "precision": precision}
