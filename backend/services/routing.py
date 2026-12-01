"""Road routing via the public OSRM server. Times assume empty roads: it has no traffic data."""
from typing import Optional

import httpx

from services.geocoder import Place

OSRM_URL = "https://router.project-osrm.org/route/v1/driving"


async def driving_route(start: Place, end: Place) -> Optional[dict]:
    """Returns None when no route is available, rather than estimating one."""
    url = f"{OSRM_URL}/{start.lon},{start.lat};{end.lon},{end.lat}"
    try:
        async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": "GrihaAI/1.0"}) as client:
            response = await client.get(url, params={"overview": "false"})
            response.raise_for_status()
            data = response.json()
        if data.get("code") != "Ok" or not data.get("routes"):
            return None
        route = data["routes"][0]
        return {
            "distance_km": round(route["distance"] / 1000, 1),
            "duration_mins": max(1, round(route["duration"] / 60)),
        }
    except Exception as exc:
        print(f"  [routing] OSRM request failed: {exc!r}")
        return None
