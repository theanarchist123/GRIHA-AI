from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
from database.models.search_profile import SearchProfile
from database.models.user import User
from services.activity_logger import log_activity
import json
import google.generativeai as genai
from config import settings

router = APIRouter(prefix="/api/search", tags=["Search"])


class ProfileCreateRequest(BaseModel):
    clerk_id: str
    email: Optional[str] = None
    name: Optional[str] = None
    intent: str = "rent"
    city: str = ""
    localities: List[str] = []
    locations: List[str] = []
    budget_min: Optional[int] = 0
    budget_max: int = 100000
    bhk: str = "Any BHK"
    must_haves: List[str] = []
    deal_breakers: List[str] = []
    commute_destination: Optional[str] = None


@router.post("/profile")
async def save_search_profile(req: ProfileCreateRequest):
    user = await User.find_one(User.clerk_id == req.clerk_id)
    if not user:
        user = User(
            clerk_id=req.clerk_id,
            email=req.email or f"{req.clerk_id}@clerk.local",
            name=req.name or "Home Seeker",
            onboarding_completed=True,
        )
        await user.insert()

    # Deactivate existing active profiles for this user
    existing_profiles = await SearchProfile.find(
        SearchProfile.user.id == user.id,
        SearchProfile.active == True,
    ).to_list()
    for profile in existing_profiles:
        profile.active = False
        await profile.save()

    resolved_localities = req.localities or req.locations or ([req.city] if req.city else [])
    resolved_city = req.city or (resolved_localities[0].split(",")[-1].strip() if resolved_localities else "Mumbai")

    new_profile = SearchProfile(
        user=user.id,
        intent=req.intent or "rent",
        city=resolved_city,
        localities=resolved_localities,
        budget_min=req.budget_min,
        budget_max=req.budget_max,
        size=req.bhk or "Any BHK",
        must_haves=req.must_haves,
        deal_breakers=req.deal_breakers,
        commute_destination=req.commute_destination,
        active=True,
        updated_at=datetime.now(timezone.utc),
    )

    await new_profile.insert()

    user.onboarding_completed = True
    await user.save()

    location_label = ", ".join(resolved_localities[:2]) or resolved_city
    await log_activity(
        user_id=req.clerk_id,
        activity_type="system",
        text=f"Search profile set for {new_profile.size} in {location_label}",
        property_name=location_label,
        action_label="Preferences",
        action_href="/preferences",
    )

    return {"status": "success", "message": "Search profile saved", "profile_id": str(new_profile.id)}

class NaturalSearchRequest(BaseModel):
    query: str

@router.post("/natural")
async def natural_language_search(req: NaturalSearchRequest):
    """Parses a natural language query into structured search filters."""
    prompt = f"""
You are an AI assistant for a real estate app (Griha AI) in India.
Extract search filters from the following natural language query: "{req.query}"

Return a JSON object with the following keys (use null/empty if not specified):
- locations: list of strings (e.g. ["Bandra West", "Powai"])
- min_budget: integer (e.g. 50000)
- max_budget: integer (e.g. 150000). (Translate phrases like "under 1.5L" to 150000, "1.5 lakhs" to 150000)
- bhk: string (e.g. "1 BHK", "2 BHK", "3 BHK", "4 BHK")
- property_type: string (e.g. "apartment", "villa", "independent house")
- amenities: list of strings (e.g. ["Gymnasium", "Swimming Pool", "Security"])

Respond ONLY with valid JSON. Do not include markdown formatting or backticks.
"""
    try:
        genai.configure(api_key=settings.gemini_api_key)
        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        
        # Clean up possible markdown
        text = response.text.strip()
        if text.startswith("```json"):
            text = text[7:]
        if text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
            
        parsed_filters = json.loads(text.strip())
        return {"status": "success", "data": parsed_filters}
    except Exception as e:
        print(f"[Search API] Failed to parse natural query: {e}")
        # Fallback to empty if AI fails
        return {"status": "success", "data": {
            "locations": [],
            "min_budget": None,
            "max_budget": None,
            "bhk": None,
            "property_type": None,
            "amenities": []
        }}