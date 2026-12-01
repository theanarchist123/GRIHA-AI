import asyncio
import json
import re
from typing import List, Dict, Any, Tuple

import httpx
from services.ai_client import generate_llm_text
from services.geocoder import MapUnavailable, find_property, haversine

PHOTON_URL = "https://photon.komoot.io/api/"
INDIA_BBOX = "68.1,6.5,97.4,35.7"
HTTP_HEADERS = {"User-Agent": "griha-ai-locations/1.0"}

CITY_FALLBACK_COORDS: Dict[str, Tuple[float, float]] = {
    "pune": (18.5204, 73.8567),
    "mumbai": (19.0760, 72.8777),
    "bangalore": (12.9716, 77.5946),
    "bengaluru": (12.9716, 77.5946),
    "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "gurgaon": (28.4595, 77.0266),
    "gurugram": (28.4595, 77.0266),
    "noida": (28.5355, 77.3910),
    "kolkata": (22.5726, 88.3639),
    "thane": (19.2183, 72.9781),
    "navi mumbai": (19.0330, 73.0297),
    "ahmedabad": (23.0225, 72.5714),
    "pimpri": (18.6298, 73.7997),
    "chinchwad": (18.6298, 73.7997),
}


class NeighbourhoodChatAgent:
    def __init__(self):
        self.model = "nemotron-3-nano:30b"
        self._amenities_cache: Dict[str, List[Dict]] = {}

    async def _ollama_generate(self, prompt: str, format_json: bool = False) -> str:
        """Call Ollama when configured, otherwise fall back to Gemini."""
        return await generate_llm_text(prompt, format_json=format_json, ollama_model=self.model)

    @staticmethod
    def _clean_address_for_geocoding(address: str) -> str:
        """Strip listing noise (e.g. '2 BHK Flat for Rent in ') and duplicate city tokens."""
        cleaned = re.sub(
            r"^\s*(?:\d+\s*\+?\s*(?:bhk|rk)\s+)?(?:flat|flats|apartment|apartments|house|villa|studio|property|room|home)s?\s+(?:for\s+(?:rent|sale)\s+)?(?:in|at|near|of)\s+",
            "",
            address or "",
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
        parts = []
        seen = set()
        for p in cleaned.split(","):
            token = p.strip()
            if not token:
                continue
            key = token.lower()
            if key not in seen:
                seen.add(key)
                parts.append(token)
        return ", ".join(parts)

    @staticmethod
    def _resolve_city_fallback(address: str, fallback_city: str | None = None) -> Tuple[float, float]:
        haystack = f"{address or ''} {fallback_city or ''}".lower()
        for city_key, coords in CITY_FALLBACK_COORDS.items():
            if city_key in haystack:
                return coords
        return (19.0760, 72.8777)

    async def geocode_address(
        self,
        address: str,
        allow_fallback: bool = True,
        fallback_city: str | None = None,
    ) -> Tuple[float | None, float | None]:
        """
        Coordinates for a "Building, Locality, City" address: the building, else its locality.
        With allow_fallback, an unknown address resolves to the city center (for map views only).
        """
        parts = [p.strip() for p in self._clean_address_for_geocoding(address).split(",") if p.strip()]
        if parts:
            city = fallback_city or parts[-1]
            others = [p for p in parts if p.lower() != city.lower()]
            locality = others[-1] if others else None
            name = others[0] if len(others) > 1 else None
            near = CITY_FALLBACK_COORDS.get(city.lower())
            try:
                place, _ = await find_property(name, locality, city, near=near)
            except MapUnavailable:
                place = None
            if place:
                return place.lat, place.lon
        if allow_fallback:
            return self._resolve_city_fallback(address, fallback_city)
        return None, None

    @staticmethod
    def _keyword_fallback_terms(query: str) -> List[str]:
        q = (query or "").lower()
        mapping = [
            (["school", "college", "university", "education"], ["school", "college"]),
            (["hospital", "clinic", "doctor", "medical", "pharmacy"], ["hospital", "clinic", "pharmacy"]),
            (["metro", "train", "railway", "station", "transit", "bus"], ["metro station", "railway station"]),
            (["park", "garden", "jogging", "green"], ["park", "garden"]),
            (["restaurant", "food", "cafe", "coffee", "dining"], ["restaurant", "cafe"]),
            (["mall", "shopping", "market", "grocery", "supermarket"], ["supermarket", "mall"]),
            (["hotel", "stay", "lodge"], ["hotel"]),
            (["gym", "fitness"], ["gym"]),
            (["bank", "atm"], ["bank", "atm"]),
        ]
        matched: List[str] = []
        for keywords, terms in mapping:
            if any(k in q for k in keywords):
                matched.extend(terms)
        return list(dict.fromkeys(matched)) or ["supermarket", "metro station", "hospital"]

    async def extract_search_terms(self, query: str) -> List[str]:
        """Convert a user question into place search terms via LLM with keyword fallback."""
        prompt = f"""
You are converting a user's question about a neighbourhood into search terms for finding nearby places.
User Query: "{query}"

What kind of places is the user looking for?
Return ONLY a valid JSON array of simple search term strings.
Examples:
- "where is the nearest supermarket" -> ["supermarket"]
- "hospitals nearby" -> ["hospital", "clinic"]
- "parks and gardens" -> ["park", "garden"]
- "metro station" -> ["metro station", "railway station"]
- "schools" -> ["school"]
- "restaurants and cafes" -> ["restaurant", "cafe"]

Return ONLY the JSON array, no markdown, no explanation.
        """
        try:
            raw = await self._ollama_generate(prompt, format_json=True)
            raw = raw.strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1] if "\n" in raw else raw
                if raw.endswith("```"):
                    raw = raw[:-3]
                raw = raw.strip()
                if raw.startswith("json"):
                    raw = raw[4:].strip()
            terms = json.loads(raw)
            if isinstance(terms, list) and terms:
                return [str(t) for t in terms]
        except Exception as e:
            print(f"[Search Term Extract Error] {e}")
        return self._keyword_fallback_terms(query)

    _OSM_TAG_MAP = {
        "school": "amenity:school",
        "college": "amenity:college",
        "university": "amenity:university",
        "hospital": "amenity:hospital",
        "clinic": "amenity:clinic",
        "pharmacy": "amenity:pharmacy",
        "metro station": "railway:station",
        "train station": "railway:station",
        "railway station": "railway:station",
        "hotel": "tourism:hotel",
        "supermarket": "shop:supermarket",
        "mall": "shop:mall",
        "park": "leisure:park",
        "garden": "leisure:garden",
        "restaurant": "amenity:restaurant",
        "cafe": "amenity:cafe",
        "gym": "leisure:fitness_centre",
        "bank": "amenity:bank",
        "atm": "amenity:atm",
    }

    async def fetch_nearby_places(self, lat: float, lng: float, search_terms: List[str], radius: int = 2000) -> List[Dict]:
        """Fetch nearby POIs concurrently using Photon with bbox + osm_tag filtering."""
        max_dist = max(radius, 3500)
        offset = max_dist / 111000.0
        bbox = f"{lng - offset},{lat - offset},{lng + offset},{lat + offset}"

        async def _query_photon(client: httpx.AsyncClient, term: str, osm_tag: str | None) -> List[Dict]:
            params: Dict[str, Any] = {
                "q": term,
                "bbox": bbox,
                "lat": lat,
                "lon": lng,
                "limit": 6,
                "lang": "en",
            }
            if osm_tag:
                params["osm_tag"] = osm_tag
            resp = await client.get(PHOTON_URL, params=params, headers=HTTP_HEADERS, timeout=8.0)
            resp.raise_for_status()
            items: List[Dict] = []
            for feat in resp.json().get("features") or []:
                coords = feat.get("geometry", {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                pt_lng, pt_lat = float(coords[0]), float(coords[1])
                distance_m = int(haversine(lat, lng, pt_lat, pt_lng))
                if distance_m > max_dist:
                    continue
                props = feat.get("properties", {}) or {}
                name = (props.get("name") or props.get("street") or "").strip()
                if not name:
                    continue
                items.append({
                    "name": name,
                    "lat": pt_lat,
                    "lng": pt_lng,
                    "distance_m": distance_m,
                    "tags": {"type": term},
                })
            return items

        async def _search_term(client: httpx.AsyncClient, term: str) -> List[Dict]:
            try:
                osm_tag = self._OSM_TAG_MAP.get(term.lower().strip())
                items = await _query_photon(client, term, osm_tag)
                if not items and osm_tag:
                    items = await _query_photon(client, term, None)
                return items
            except Exception as e:
                print(f"[Photon POI Error] {term}: {e}")
                return []

        async with httpx.AsyncClient(verify=True) as client:
            batches = await asyncio.gather(*[_search_term(client, t) for t in search_terms[:6]])

        all_results = [item for batch in batches for item in batch]
        all_results.sort(key=lambda x: x["distance_m"])

        seen = set()
        filtered = []
        for r in all_results:
            key = r["name"].lower()
            if key not in seen:
                seen.add(key)
                filtered.append(r)

        return filtered[:10]

    async def chat(self, property_id: str, property_address: str, property_title: str, query: str) -> Dict[str, Any]:
        """Full pipeline: Geocode -> Extract Intent -> Photon POI Search -> LLM Format."""
        lat, lng = await self.geocode_address(property_address)

        search_terms = await self.extract_search_terms(query)
        pois = await self.fetch_nearby_places(lat, lng, search_terms)

        poi_summary = ""
        for p in pois:
            poi_summary += f"- {p['name']} (Distance: {p['distance_m']}m)\n"

        prompt = f"""
You are a helpful real estate assistant (Griha AI).
The user asked: "{query}" about the property at "{property_title}" ({property_address}).

I searched the map and found these nearby places:
{poi_summary if poi_summary else "None found within 3.5km."}

Respond to the user naturally and concisely. Highlight the closest or most relevant options.
If no places were found, politely state that. Don't mention OpenStreetMap or Overpass API.

Limit response to 2-3 short paragraphs.
"""
        try:
            answer = await self._ollama_generate(prompt)
        except Exception as e:
            print(f"[LLM Chat Error] {e}")
            if pois:
                top = ", ".join(f"{p['name']} ({p['distance_m']}m)" for p in pois[:3])
                answer = f"Here are the closest places matching your query near {property_title}: {top}."
            else:
                answer = f"I couldn't find matching places within 3.5 km of {property_title}. Try asking about schools, hospitals, metro stations, or supermarkets."

        return {
            "answer": answer,
            "property_center": {"lat": lat, "lng": lng, "address": property_address},
            "markers": pois,
        }
