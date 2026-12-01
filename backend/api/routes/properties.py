import re
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from database.models.property import Property
from database.models.search_history import SearchHistory
from database.models.match import Match
from database.models.user import User
from database.models.activity_log import ActivityLog
from bson import ObjectId
from services.gemini_property_content import GeminiPropertyContentService
from services.activity_logger import log_activity

router = APIRouter(prefix="/api/properties", tags=["Properties"])
content_service = GeminiPropertyContentService()


async def record_search_history(
    clerk_id: Optional[str],
    location: Optional[str] = None,
    bhk: Optional[str] = None,
    gated: bool = False,
    pet: bool = False,
    parking: bool = False,
    property_ids: Optional[list[str]] = None,
) -> None:
    """Upsert a user's search history entry with the matched/scraped property IDs."""
    if not clerk_id:
        return

    norm_location = (location or "").strip() or None
    norm_bhk = bhk.strip() if bhk and bhk != "Any BHK" else "Any BHK"
    ids_to_store = [pid for pid in dict.fromkeys(property_ids or []) if pid]

    if not norm_location and norm_bhk == "Any BHK" and not gated and not pet and not parking:
        return

    now = datetime.now(timezone.utc)
    existing = await SearchHistory.find_one(
        SearchHistory.clerk_id == clerk_id,
        SearchHistory.location == norm_location,
        SearchHistory.bhk == norm_bhk,
        SearchHistory.gated == gated,
        SearchHistory.pet == pet,
        SearchHistory.parking == parking,
    )

    if existing:
        merged_ids = list(dict.fromkeys([*ids_to_store, *(existing.property_ids or [])]))
        existing.property_ids = merged_ids[:60]
        existing.created_at = now
        await existing.save()
    else:
        entry = SearchHistory(
            clerk_id=clerk_id,
            location=norm_location,
            bhk=norm_bhk,
            gated=gated,
            pet=pet,
            parking=parking,
            property_ids=ids_to_store[:60],
            created_at=now,
        )
        await entry.insert()


def _normalize_location(location: Optional[str]) -> Optional[str]:
    if not location:
        return None
    parts = [part.strip() for part in location.split(",") if part.strip()]
    return parts[0] if parts else None


def _build_location_clause(location: Optional[str]) -> Optional[dict]:
    if not location:
        return None

    raw = location.strip()
    if not raw:
        return None

    # Use the locality (first part before comma) as the primary search term.
    # Don't split "Mumbai" or "West" individually — they're too broad.
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    locality = parts[0] if parts else raw

    or_conditions: list[dict] = []
    # Match against the locality name (most specific)
    pattern = re.escape(locality)
    for field in ("locality", "city", "address", "apartment_name"):
        or_conditions.append({field: {"$regex": pattern, "$options": "i"}})

    return {"$or": or_conditions} if or_conditions else None


def _real_listings_guard() -> list[dict]:
    return [
        {"is_fake": {"$ne": True}},
        {"external_id": {"$not": {"$regex": r"^scraped-", "$options": "i"}}},
        {"source_url": {"$not": {"$regex": r"example\\.com", "$options": "i"}}},
    ]


def _list_items(properties: list[Property]) -> list[dict]:
    """List responses omit the embedding: hundreds of floats per property that no page uses."""
    return [jsonable_encoder(p, exclude={"embedding"}) for p in properties]


async def _enrich_missing_card_content(properties: list[Property], limit: int = 6) -> None:
    pending = [prop for prop in properties if not prop.ai_card_summary][:limit]
    for prop in pending:
        try:
            await content_service.enrich_property(prop)
        except Exception:
            continue

@router.get("/")
async def list_properties(
    location: Optional[str] = None,
    bhk: Optional[str] = None,
    min_price: Optional[int] = None,
    max_price: Optional[int] = None,
    skip: int = 0,
    limit: int = 20,
):
    query = {}
    location_clause = _build_location_clause(location)
    if location_clause:
        query.update(location_clause)
    if bhk and bhk != "Any BHK":
        query["bhk"] = {"$regex": bhk.split()[0], "$options": "i"}
    if min_price is not None or max_price is not None:
        price_query = {}
        if min_price is not None:
            price_query["$gte"] = min_price
        if max_price is not None and max_price > 0:
            price_query["$lte"] = max_price
        if price_query:
            query["price"] = price_query

    conditions = _real_listings_guard()
    if query:
        conditions.append(query)

    final_query = {"$and": conditions} if len(conditions) > 1 else conditions[0]
    total = await Property.find(final_query).count()
    properties = await Property.find(final_query).sort("-created_at").skip(skip).limit(limit).to_list()
    # Run enrichment in the background so we don't block the API response
    asyncio.create_task(_enrich_missing_card_content(properties))
    return {"status": "success", "data": _list_items(properties), "total": total, "skip": skip, "limit": limit}

@router.get("/my-matches")
async def get_my_matches(clerk_id: Optional[str] = None, limit: int = 30):
    """Return listings exclusively from the requesting user's search history / matches."""
    if not clerk_id:
        return {"status": "success", "data": [], "total": 0, "has_history": False}

    history_entries = (
        await SearchHistory.find(SearchHistory.clerk_id == clerk_id)
        .sort("-created_at")
        .limit(20)
        .to_list()
    )

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for entry in history_entries:
        for pid in entry.property_ids or []:
            if pid not in seen and ObjectId.is_valid(pid):
                seen.add(pid)
                ordered_ids.append(pid)

    # Include any personalized Match entries for this user
    user = await User.find_one(User.clerk_id == clerk_id)
    if user:
        user_matches = (
            await Match.find(Match.user.id == user.id)
            .sort("-match_score")
            .limit(limit)
            .to_list()
        )
        for m in user_matches:
            pid = str(m.property.ref.id) if hasattr(m.property, "ref") else str(m.property)
            if pid not in seen and ObjectId.is_valid(pid):
                seen.add(pid)
                ordered_ids.append(pid)

    if not ordered_ids:
        return {
            "status": "success",
            "data": [],
            "total": 0,
            "has_history": len(history_entries) > 0,
        }

    target_ids = [ObjectId(pid) for pid in ordered_ids[:limit]]
    conditions = _real_listings_guard()
    conditions.append({"_id": {"$in": target_ids}})
    props = await Property.find({"$and": conditions}).to_list()

    props_by_id = {str(p.id): p for p in props}
    ordered_props = [props_by_id[pid] for pid in ordered_ids if pid in props_by_id][:limit]

    asyncio.create_task(_enrich_missing_card_content(ordered_props))
    return {
        "status": "success",
        "data": _list_items(ordered_props),
        "total": len(ordered_props),
        "has_history": True,
    }


@router.get("/search")
async def search_properties(
    location: Optional[str] = None,
    bhk: Optional[str] = None,
    gated: bool = False,
    pet: bool = False,
    parking: bool = False,
    sort_by: str = "newest",
    furnishing: Optional[str] = None,
    min_sqft: Optional[int] = None,
    max_sqft: Optional[int] = None,
    clerk_id: Optional[str] = None,
    record_history: bool = True,
    skip: int = 0,
    limit: int = 20,
):
    has_active_filters = (
        bool(location and location.strip())
        or bool(bhk and bhk != "Any BHK")
        or gated
        or pet
        or parking
        or bool(furnishing)
        or min_sqft is not None
        or max_sqft is not None
    )

    # Without active filters, return only this user's search-history matches (or empty)
    if not has_active_filters:
        my_matches = await get_my_matches(clerk_id=clerk_id, limit=limit)
        return {
            "status": "success",
            "data": my_matches["data"],
            "total": my_matches["total"],
            "skip": skip,
            "limit": limit,
            "fallback_applied": False,
            "meta": {"fallback_applied": False, "requested_bhk": None, "has_history": my_matches["has_history"]},
        }

    conditions = _real_listings_guard()
    location_clause = _build_location_clause(location)
    if location_clause:
        conditions.append(location_clause)
    base_conditions = list(conditions)

    requested_bhk = bhk if bhk and bhk != "Any BHK" else None
    if bhk and bhk != "Any BHK":
        conditions.append({"bhk": {"$regex": bhk.split()[0], "$options": "i"}})

    if gated:
        conditions.append({"amenities": {"$elemMatch": {"$regex": "gated", "$options": "i"}}})
    if pet:
        conditions.append({"amenities": {"$elemMatch": {"$regex": "pet", "$options": "i"}}})
    if parking:
        conditions.append({"amenities": {"$elemMatch": {"$regex": "parking", "$options": "i"}}})
    if furnishing:
        conditions.append({"furnished_status": {"$regex": furnishing, "$options": "i"}})
    if min_sqft is not None or max_sqft is not None:
        sqft_query = {}
        if min_sqft is not None:
            sqft_query["$gte"] = min_sqft
        if max_sqft is not None and max_sqft > 0:
            sqft_query["$lte"] = max_sqft
        if sqft_query:
            conditions.append({"size_sqft": sqft_query})

    query = {}
    if len(conditions) == 1:
        query = conditions[0]
    elif len(conditions) > 1:
        query = {"$and": conditions}

    sort_mapping = {
        "newest": "-created_at",
        "price_asc": "+price",
        "price_desc": "-price"
    }
    sort_expr = sort_mapping.get(sort_by, "-created_at")

    total = await Property.find(query).count()
    search_query = Property.find(query).sort(sort_expr).skip(skip).limit(limit)

    results = await search_query.to_list()

    fallback_applied = False
    # If no exact BHK inventory exists for the location, gracefully fallback
    # to location-level results so users still see available listings.
    if requested_bhk and not results and skip == 0:
        fallback_query = {}
        if len(base_conditions) == 1:
            fallback_query = base_conditions[0]
        elif len(base_conditions) > 1:
            fallback_query = {"$and": base_conditions}

        total = await Property.find(fallback_query).count()
        results = await Property.find(fallback_query).sort(sort_expr).skip(skip).limit(limit).to_list()
        fallback_applied = True

    if clerk_id and record_history and skip == 0:
        matched_ids = [str(p.id) for p in results if p.id]
        await record_search_history(
            clerk_id=clerk_id,
            location=location,
            bhk=bhk,
            gated=gated,
            pet=pet,
            parking=parking,
            property_ids=matched_ids,
        )
        if results and location:
            search_text = f"Searched {requested_bhk or 'homes'} in {location.strip()} — {len(results)} match{'es' if len(results) != 1 else ''}"
            recent_cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
            dup = await ActivityLog.find_one(
                ActivityLog.user_id == clerk_id,
                ActivityLog.text == search_text,
                ActivityLog.created_at >= recent_cutoff,
            )
            if not dup:
                await log_activity(
                    user_id=clerk_id,
                    activity_type="match",
                    text=search_text,
                    property_name=location.strip(),
                    action_label="View",
                    action_href=f"/dashboard?location={location.strip()}",
                )

    asyncio.create_task(_enrich_missing_card_content(results))
    return {
        "status": "success",
        "data": _list_items(results),
        "total": total,
        "skip": skip,
        "limit": limit,
        "fallback_applied": fallback_applied,
        "meta": {
            "fallback_applied": fallback_applied,
            "requested_bhk": requested_bhk,
        },
    }

@router.get("/{property_id}")
async def get_property(property_id: str):
    if not ObjectId.is_valid(property_id):
        raise HTTPException(status_code=400, detail="Invalid ID format")
    
    property = await Property.get(ObjectId(property_id))
    if not property:
        raise HTTPException(status_code=404, detail="Property not found")

    if not property.ai_detail_overview or not property.ai_card_summary:
        asyncio.create_task(content_service.enrich_property(property))
        
    return {"status": "success", "data": property}

@router.get("/{property_id}/move-in-cost")
async def get_move_in_cost(property_id: str):
    if not ObjectId.is_valid(property_id):
        raise HTTPException(status_code=400, detail="Invalid ID format")
    
    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(status_code=404, detail="Property not found")
        
    city = (prop.city or "").lower()
    rent = prop.price or 0
    
    # Heuristics for Indian cities
    deposit_months = 2
    if "bangalore" in city or "bengaluru" in city:
        deposit_months = 5 # Standard BLR
    elif "mumbai" in city:
        deposit_months = 3 # Standard MUM
    
    deposit = rent * deposit_months
    brokerage = rent * 1 # Usually 1 month
    advance_rent = rent * 1 # 1st month rent
    society_transfer = 5000
    moving_painting = 8000
    
    return {
        "status": "success",
        "data": {
            "breakdown": [
                {"label": f"Security Deposit ({deposit_months} months)", "value": deposit, "type": "refundable"},
                {"label": "1st Month Rent in Advance", "value": advance_rent, "type": "rent"},
                {"label": "Brokerage (1 month)", "value": brokerage, "type": "fee"},
                {"label": "Society Move-in/Transfer Charges", "value": society_transfer, "type": "fee"},
                {"label": "Painting & Cleaning (Estimated)", "value": moving_painting, "type": "fee"}
            ],
            "total": deposit + brokerage + advance_rent + society_transfer + moving_painting,
            "deposit": deposit,
            "fees": brokerage + society_transfer + moving_painting,
            "advance_rent": advance_rent
        }
    }

@router.get("/{property_id}/investment")
async def get_investment_analytics(property_id: str):
    if not ObjectId.is_valid(property_id):
        raise HTTPException(status_code=400, detail="Invalid ID format")
    
    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(status_code=404, detail="Property not found")
        
    rent = prop.price or 0
    # Estimate property value assuming 3% yield (typical for India residential)
    estimated_value = rent * 12 / 0.03 if rent else 0
    
    years = [1, 2, 3, 4, 5]
    appreciation_rate = 0.06 # 6% capital appreciation
    rent_increase_rate = 0.05 # 5% rental increase
    
    projected_values = [estimated_value * ((1 + appreciation_rate) ** y) for y in years]
    projected_rents = [rent * 12 * ((1 + rent_increase_rate) ** y) for y in years]
    
    return {
        "status": "success",
        "data": {
            "estimated_value": estimated_value,
            "rental_yield": 3.0,
            "annual_appreciation": appreciation_rate * 100,
            "projections": [
                {
                    "year": f"Year {y}",
                    "property_value": round(val),
                    "annual_rent": round(rnt)
                }
                for y, val, rnt in zip(years, projected_values, projected_rents)
            ]
        }
    }

from services.neighbourhood_chat_agent import NeighbourhoodChatAgent
chat_agent = NeighbourhoodChatAgent()

import httpx

@router.get("/commute/calculate")
async def calculate_commute(
    origin: str,
    destination: str,
    city: Optional[str] = None,
    orig_lat: Optional[float] = None,
    orig_lon: Optional[float] = None,
    dest_lat: Optional[float] = None,
    dest_lon: Optional[float] = None,
):
    """Calculate commute using strict Photon geocoding (with optional pre-resolved coords) and OSRM road routing."""
    if orig_lat is None or orig_lon is None:
        orig_lat, orig_lon = await chat_agent.geocode_address(
            origin,
            allow_fallback=False,
            fallback_city=city,
        )
    if orig_lat is None or orig_lon is None:
        return {"status": "error", "message": "Could not geocode property origin location"}

    dest_clean = destination.strip()
    if dest_lat is None or dest_lon is None:
        if city and city.strip() and city.strip().lower() not in dest_clean.lower():
            dest_lat, dest_lon = await chat_agent.geocode_address(
                f"{dest_clean}, {city.strip()}",
                allow_fallback=False,
                bias_lat=orig_lat,
                bias_lon=orig_lon,
                fallback_city=city,
            )
        if dest_lat is None or dest_lon is None:
            dest_lat, dest_lon = await chat_agent.geocode_address(
                dest_clean,
                allow_fallback=False,
                bias_lat=orig_lat,
                bias_lon=orig_lon,
                fallback_city=city,
            )

    if dest_lat is None or dest_lon is None:
        return {
            "status": "error",
            "message": f"Could not find '{dest_clean}'. Try a more specific landmark, locality, or city name.",
        }

    # Get route from OSRM with haversine road-factor fallback
    from services.neighbourhood_chat_agent import haversine

    duration_sec: float | None = None
    distance_m: float | None = None
    try:
        async with httpx.AsyncClient(verify=True, timeout=10.0) as client:
            osrm_url = (
                f"https://router.project-osrm.org/route/v1/driving/"
                f"{orig_lon},{orig_lat};{dest_lon},{dest_lat}?overview=false"
            )
            route_res = await client.get(osrm_url, headers={"User-Agent": "GrihaAI/1.0"})
            route_data = route_res.json()

            if route_data.get("code") == "Ok" and route_data.get("routes"):
                duration_sec = float(route_data["routes"][0]["duration"])
                distance_m = float(route_data["routes"][0]["distance"])
    except Exception as e:
        print(f"Commute OSRM error (using haversine road estimate): {e}")

    if distance_m is None or duration_sec is None:
        straight_m = haversine(orig_lat, orig_lon, dest_lat, dest_lon)
        distance_m = straight_m * 1.35  # Indian urban road detour factor
        # Average urban driving speed ~26 km/h
        duration_sec = (distance_m / 1000.0) / 26.0 * 3600.0

    driving_mins = max(1, round(duration_sec / 60)) if distance_m > 50 else 0
    distance_km = round(distance_m / 1000, 1)

    if distance_m <= 1200:
        transit_mins = max(1, round(distance_m / 80))  # walking (~4.8 km/h)
    else:
        transit_mins = max(driving_mins, round((distance_km / 22.0) * 60 + 8))

    return {
        "status": "success",
        "data": {
            "driving": {
                "duration_mins": driving_mins,
                "distance_km": distance_km,
            },
            "transit": {
                "duration_mins": transit_mins,
            },
        },
    }

import random

@router.get("/{property_id}/similar")
async def get_similar_properties(property_id: str, limit: int = 3):
    if not ObjectId.is_valid(property_id):
        raise HTTPException(status_code=400, detail="Invalid ID format")
    
    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(status_code=404, detail="Property not found")

    similar_props = []
    if prop.embedding:
        try:
            # Try Vector Search
            pipeline = [
                {
                    "$vectorSearch": {
                        "index": "vector_index",
                        "path": "embedding",
                        "queryVector": prop.embedding,
                        "numCandidates": 100,
                        "limit": limit + 1
                    }
                },
                {
                    "$match": {
                        "_id": {"$ne": prop.id},
                        "is_fake": {"$ne": True}
                    }
                },
                {"$limit": limit}
            ]
            similar_props_docs = await Property.aggregate(pipeline).to_list()
            similar_props = [Property(**doc) for doc in similar_props_docs]
        except Exception as e:
            print(f"Vector search failed: {e}")
            
    # Fallback if vector search failed or no embedding
    if not similar_props:
        price_min = prop.price * 0.7
        price_max = prop.price * 1.3
        query = {
            "_id": {"$ne": prop.id},
            "is_fake": {"$ne": True},
            "locality": prop.locality,
            "price": {"$gte": price_min, "$lte": price_max}
        }
        similar_props = await Property.find(query).limit(limit).to_list()

    return {"status": "success", "data": similar_props}

@router.get("/{property_id}/reviews")
async def get_property_reviews(property_id: str):
    """Return mock community/society reviews for the property."""
    if not ObjectId.is_valid(property_id):
        raise HTTPException(status_code=400, detail="Invalid ID format")
    
    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(status_code=404, detail="Property not found")
        
    # Generate stable mock data based on property ID
    random.seed(property_id)
    
    score_safety = round(random.uniform(3.5, 4.9), 1)
    score_maintenance = round(random.uniform(3.0, 4.8), 1)
    score_water = round(random.uniform(3.5, 4.7), 1)
    
    total_reviews = random.randint(12, 145)
    overall_rating = round((score_safety + score_maintenance + score_water) / 3, 1)
    
    reviews = [
        {"user": "Rahul S.", "date": "2 months ago", "rating": 5, "text": "Very peaceful society, great security. Zero water cuts so far."},
        {"user": "Sneha P.", "date": "5 months ago", "rating": 4, "text": "Good amenities but visitor parking is a bit of a hassle. Maintenance team is responsive."},
        {"user": "Amit K.", "date": "8 months ago", "rating": 3, "text": "Walls are a bit thin, can hear neighbors sometimes. Otherwise okay for the rent."},
    ]
    
    random.shuffle(reviews)
    
    return {
        "status": "success",
        "data": {
            "overall_rating": overall_rating,
            "total_reviews": total_reviews,
            "categories": {
                "Safety & Security": score_safety,
                "Maintenance": score_maintenance,
                "Water & Power": score_water
            },
            "recent_reviews": reviews[:random.randint(2,3)]
        }
    }