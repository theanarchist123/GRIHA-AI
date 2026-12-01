import asyncio
import secrets
from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Depends
from typing import Optional
from pydantic import BaseModel, Field
from config import Settings, settings
from database.mongo import get_db
from database.models.property import Property
from database.models.user import User
from services.activity_logger import log_activity
from services.price_monitor import check_now, email_service, evaluate_alert
from services.price_utils import format_inr, parse_inr, target_fields

router = APIRouter(prefix="/api/alerts", tags=["Alerts"])

class AlertItemCreate(BaseModel):
    property_id: str
    title: str
    location: str
    price: str
    image: str
    user_email: str
    clerk_id: Optional[str] = None
    whatsapp_number: Optional[str] = None
    type: str = "Price Drop"
    target_percentage: float = Field(default=10.0, gt=0, lt=100)

class AlertUpdate(BaseModel):
    target_percentage: float = Field(gt=0, lt=100)


def _iso(value) -> Optional[str]:
    # Stored datetimes are UTC; MongoDB returns them without a timezone.
    if not value:
        return None
    return value.isoformat() + ("" if value.tzinfo else "+00:00")


def _serialize(item: dict) -> dict:
    original = item.get("original_price_inr")
    current = item.get("current_price_inr")
    target = item.get("target_price_inr")
    percentage = item.get("target_percentage", 10.0)
    return {
        "id": str(item["_id"]),
        "property_id": item["property_id"],
        "title": item["title"],
        "location": item["location"],
        "price": item["price"],
        "image": item["image"],
        "type": item.get("type", "3 BHK"),
        "target_percentage": percentage,
        "alertTarget": item.get("alertTarget", "N/A"),
        "saveAmount": item.get("saveAmount", "N/A"),
        "status": item.get("status", "watching"),
        "currentPrice": format_inr(current) if current else item["price"],
        "original_price_inr": original,
        "current_price_inr": current,
        "target_price_inr": target,
        "potential_saving_inr": original - target if original and target else 0,
        "price_history": [
            {"price": format_inr(h["price"]), "at": _iso(h.get("at"))}
            for h in item.get("price_history", [])
        ],
        "last_checked_at": _iso(item.get("last_checked_at")),
        "last_refresh_at": _iso(item.get("last_refresh_at")),
        "source_found": item.get("source_found"),
        "email_sent": item.get("email_sent"),
        "email_error": item.get("email_error"),
    }


def _require_internal_key(key: Optional[str]) -> None:
    expected = settings.internal_api_key
    # The default key is public in the repository, so never accept it outside local development.
    is_default = expected == Settings.model_fields["internal_api_key"].default
    local = settings.frontend_url.startswith("http://localhost")
    if (is_default and not local) or not key or not secrets.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid internal API key")


@router.post("/")
async def add_to_alerts(item: AlertItemCreate, db = Depends(get_db)):
    try:
        alerts_collection = db["alerts"]

        # Check if already exists for this user
        existing = await alerts_collection.find_one({"property_id": item.property_id, "user_email": item.user_email})
        if existing:
            return {"status": "success", "message": "Already watching", "data": {"id": str(existing["_id"])}}

        # Use the exact stored price; the submitted string is rounded for display.
        prop = await Property.get(ObjectId(item.property_id)) if ObjectId.is_valid(item.property_id) else None
        original = prop.price if prop else parse_inr(item.price)
        if original <= 0:
            raise HTTPException(status_code=422, detail="Property price is not available")

        resolved_clerk_id = item.clerk_id
        if not resolved_clerk_id and item.user_email:
            user = await User.find_one(User.email == item.user_email)
            if user:
                resolved_clerk_id = user.clerk_id

        doc = item.model_dump()
        doc.update(target_fields(original, item.target_percentage))
        doc["clerk_id"] = resolved_clerk_id
        doc["status"] = "watching"
        doc["current_price_inr"] = original
        doc["price_history"] = []

        result = await alerts_collection.insert_one(doc)
        # Records the starting price and "last checked" time.
        await evaluate_alert({**doc, "_id": result.inserted_id})

        if resolved_clerk_id:
            await log_activity(
                user_id=resolved_clerk_id,
                activity_type="alert",
                text=f"Price drop alert set ({item.target_percentage:.0f}% target)",
                property_name=item.title,
                property_id=item.property_id,
                action_label="Alerts",
                action_href="/price-drop-alerts",
            )

        return {"status": "success", "message": "Watching property", "data": {"id": str(result.inserted_id)}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/")
async def get_alerts(user_email: str, skip: int = 0, limit: int = 100, db = Depends(get_db)):
    try:
        alerts_collection = db["alerts"]
        total = await alerts_collection.count_documents({"user_email": user_email})
        cursor = alerts_collection.find({"user_email": user_email}).skip(skip).limit(limit)
        items = await cursor.to_list(length=limit)

        return {
            "status": "success",
            "data": [_serialize(item) for item in items],
            "total": total,
            "skip": skip,
            "limit": limit,
            "email_configured": email_service.is_configured,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/check")
async def check_user_alerts(user_email: str, alert_id: Optional[str] = None, db = Depends(get_db)):
    """Fetch current prices from the listing sites for this user's alerts (or one of them)."""
    query: dict = {"user_email": user_email}
    if alert_id:
        if not ObjectId.is_valid(alert_id):
            raise HTTPException(status_code=400, detail="Invalid alert ID")
        query["_id"] = ObjectId(alert_id)
    try:
        triggered = await check_now(query)
        items = await db["alerts"].find(query).to_list(length=None)
        return {
            "status": "success",
            "checked": len(items),
            "triggered": triggered,
            "not_found_at_source": sum(1 for i in items if i.get("source_found") is False),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/run-checks", status_code=202)
async def run_all_checks(background_tasks: BackgroundTasks, x_internal_key: Optional[str] = Header(default=None)):
    """
    For an external scheduler. A sleeping server (e.g. Render free tier) runs no
    background loops, so calling this wakes it and starts a check.
    """
    _require_internal_key(x_internal_key)
    background_tasks.add_task(check_now, {"status": "watching"})
    return {"status": "accepted"}

@router.post("/test-email")
async def send_test_email(recipient: str, x_internal_key: Optional[str] = Header(default=None)):
    """Verify the email setup without waiting for a price drop."""
    _require_internal_key(x_internal_key)
    sent, error = await asyncio.to_thread(
        email_service.send,
        recipient,
        "Griha AI test email",
        "<p>Email delivery for Griha AI price alerts is working.</p>",
    )
    return {
        "status": "success" if sent else "error",
        "provider": email_service.provider,
        "error": error,
    }

@router.delete("/{property_id}")
async def delete_alert(property_id: str, user_email: str, db = Depends(get_db)):
    try:
        alerts_collection = db["alerts"]
        await alerts_collection.delete_one({"property_id": property_id, "user_email": user_email})
        return {"status": "success", "message": "Alert removed"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.patch("/{alert_id}")
async def update_alert(alert_id: str, update: AlertUpdate, user_email: str, db = Depends(get_db)):
    if not ObjectId.is_valid(alert_id):
        raise HTTPException(status_code=400, detail="Invalid alert ID")
    try:
        alerts_collection = db["alerts"]
        query = {"_id": ObjectId(alert_id), "user_email": user_email}
        alert = await alerts_collection.find_one(query)
        if not alert:
            raise HTTPException(status_code=404, detail="Alert not found")

        if not alert.get("original_price_inr"):
            # Older alert: convert it to rupees first.
            await evaluate_alert({**alert, "status": "converting"})
            alert = await alerts_collection.find_one(query)

        original = alert.get("original_price_inr") or parse_inr(alert["price"])
        # A new target re-arms the alert.
        updates = {**target_fields(original, update.target_percentage), "status": "watching"}
        await alerts_collection.update_one(query, {"$set": updates})
        await evaluate_alert({**alert, **updates})

        return {"status": "success", "message": "Alert updated"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
