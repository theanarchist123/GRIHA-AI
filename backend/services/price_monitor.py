"""
Price drop monitor.

Two separate jobs:
1. Refresh  - re-run the listing scrapers for watched properties and store any new price.
              Slow and hits third-party sites, so it runs every few hours (or on demand).
2. Evaluate - compare each watching alert with the stored price and notify. Cheap, runs every minute.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from bson import ObjectId

from config import settings
from database.mongo import db
from database.models.property import Property
from database.models.notification import Notification
from database.models.user import User
from services.activity_logger import log_activity
from services.email_service import EmailService
from services.price_utils import format_inr, matches_display_price, parse_inr, target_fields
from services.whatsapp_service import WhatsAppService

email_service = EmailService()
whatsapp_service = WhatsAppService()

EVALUATE_INTERVAL_SECONDS = 60
MANUAL_REFRESH_COOLDOWN = timedelta(minutes=5)
MAX_EMAIL_ATTEMPTS = 5
EMAIL_RETRY_DELAY = timedelta(minutes=10)
MAX_PLAUSIBLE_CHANGE = 0.6  # a bigger jump than this is treated as a parsing error
HISTORY_LIMIT = 30

# One refresh at a time: scrapers are heavy for a small server.
_refresh_lock = asyncio.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    """MongoDB returns naive UTC datetimes."""
    if value and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def _load_property(property_id: str) -> Optional[Property]:
    if not ObjectId.is_valid(property_id):
        return None
    return await Property.get(ObjectId(property_id))


# ----------------------------------------------------------------------
# Refresh: get current prices from the source sites
# ----------------------------------------------------------------------

def _build_scrapers() -> list:
    from services.scrapers import (
        HousingScraper,
        MagicBricksScraper,
        NinetyNineAcresScraper,
        NoBrokerScraper,
    )

    return [MagicBricksScraper(), NinetyNineAcresScraper(), NoBrokerScraper(), HousingScraper()]


async def _scrape_prices(locality: str, city: str, bhk: str) -> dict[str, float]:
    """Return {external_id: price} for one search."""

    async def _run(scraper):
        try:
            return await asyncio.wait_for(scraper.scrape(locality, city, bhk, limit=10), timeout=30.0)
        except Exception as exc:
            print(f"  [price-monitor] {scraper.PLATFORM_NAME} refresh failed: {exc!r}")
            return []

    prices: dict[str, float] = {}
    for listings in await asyncio.gather(*(_run(s) for s in _build_scrapers())):
        for listing in listings:
            if listing.get("external_id") and listing.get("price"):
                prices.setdefault(listing["external_id"], float(listing["price"]))
    return prices


async def refresh_alert_prices(alerts: Iterable[dict], min_age: timedelta) -> None:
    """
    Re-scrape the listings behind these alerts, skipping any refreshed within `min_age`.
    Records on each alert whether its listing was actually found at the source.
    """
    collection = db["alerts"]

    # Several alerts often share one search, so group them to scrape once.
    groups: dict[tuple, list] = {}
    for alert in alerts:
        prop = await _load_property(alert["property_id"])
        if prop:
            groups.setdefault((prop.locality, prop.city, prop.bhk), []).append(alert["_id"])

    for (locality, city, bhk), alert_ids in groups.items():
        async with _refresh_lock:
            # Re-read under the lock: another caller may have just refreshed these.
            due = []
            for alert_id in alert_ids:
                alert = await collection.find_one({"_id": alert_id})
                if not alert:
                    continue
                last = _aware(alert.get("last_refresh_at"))
                if last and _now() - last < min_age:
                    continue
                prop = await _load_property(alert["property_id"])
                if prop:
                    due.append((alert, prop))
            if not due:
                continue

            prices = await _scrape_prices(locality, city, bhk)

            for alert, prop in due:
                new_price = prices.get(prop.external_id)
                if new_price and prop.price > 0 and abs(new_price - prop.price) / prop.price > MAX_PLAUSIBLE_CHANGE:
                    print(f"  [price-monitor] Ignoring implausible price for {prop.title}: {prop.price} -> {new_price}")
                    new_price = None

                if new_price and new_price != prop.price:
                    prop.price = new_price
                    prop.updated_at = _now()
                    await prop.save()

                await collection.update_one(
                    {"_id": alert["_id"]},
                    {"$set": {"last_refresh_at": _now(), "source_found": bool(new_price)}},
                )


# ----------------------------------------------------------------------
# Evaluate: compare stored price with target, notify once
# ----------------------------------------------------------------------

async def _ensure_inr_alert(alert: dict, prop: Property) -> dict:
    """
    Repair alerts created before prices were stored in rupees
    (their baseline was '₹45K' -> 45, so they could never trigger).
    """
    if alert.get("original_price_inr"):
        return alert

    shown = alert.get("price", "")
    if matches_display_price(shown, prop.price):
        original = prop.price  # unchanged since subscribing, so use the exact figure
    else:
        original = parse_inr(shown) or prop.price

    updates = target_fields(original, alert.get("target_percentage", 10.0))
    updates["current_price_inr"] = original
    updates["price_history"] = [{"price": original, "at": _now()}]
    await db["alerts"].update_one({"_id": alert["_id"]}, {"$set": updates})
    return {**alert, **updates}


async def _resolve_clerk_id(alert: dict) -> Optional[str]:
    if alert.get("clerk_id"):
        return alert["clerk_id"]
    user = await User.find_one(User.email == alert.get("user_email"))
    return user.clerk_id if user else None


async def _send_alert_email(alert: dict, title: str, current_price: float) -> bool:
    sent, error = await asyncio.to_thread(
        email_service.send_price_drop_alert,
        recipient_email=alert["user_email"],
        property_title=title,
        original_price=alert["original_price_inr"],
        new_price=current_price,
        target_price=alert["target_price_inr"],
        property_url=f"{settings.frontend_url.rstrip('/')}/property/{alert['property_id']}",
    )
    await db["alerts"].update_one(
        {"_id": alert["_id"]},
        {
            "$set": {"email_sent": sent, "email_error": error, "email_attempted_at": _now()},
            "$inc": {"email_attempts": 1},
        },
    )
    return sent


async def _notify(alert: dict, prop: Property) -> None:
    """Send every channel independently so one failure doesn't block the others."""
    property_id = alert["property_id"]
    price_text = format_inr(prop.price)

    try:
        clerk_id = await _resolve_clerk_id(alert)
        if clerk_id:
            await Notification(
                clerk_id=clerk_id,
                type="price_drop",
                title="Price Drop Alert! 📉",
                message=f"The price of {prop.title} has dropped to {price_text}",
                priority="high",
                action_url=f"/property/{property_id}",
            ).insert()
            await log_activity(
                user_id=clerk_id,
                activity_type="alert",
                text=f"Price dropped to {price_text}",
                property_name=prop.title,
                property_id=property_id,
                action_label="View",
                action_href=f"/property/{property_id}",
            )
        else:
            print(f"  [price-monitor] No user found for alert {alert['_id']}; skipping in-app notification")
    except Exception as exc:
        print(f"  [price-monitor] In-app notification failed: {exc}")

    try:
        await _send_alert_email(alert, prop.title, prop.price)
    except Exception as exc:
        print(f"  [price-monitor] Email step failed: {exc}")

    if alert.get("whatsapp_number"):
        try:
            await asyncio.to_thread(
                whatsapp_service.send_price_drop_alert,
                to_number=alert["whatsapp_number"],
                property_title=prop.title,
                original_price=alert["original_price_inr"],
                new_price=prop.price,
                property_url=f"{settings.frontend_url.rstrip('/')}/property/{property_id}",
            )
        except Exception as exc:
            print(f"  [price-monitor] WhatsApp failed: {exc}")


async def evaluate_alert(alert: dict) -> bool:
    """Update one alert from the stored property price. Returns True if it triggered now."""
    collection = db["alerts"]
    prop = await _load_property(alert["property_id"])
    if not prop or prop.price <= 0:
        return False

    alert = await _ensure_inr_alert(alert, prop)
    updates = {"current_price_inr": prop.price, "last_checked_at": _now()}

    previous = alert.get("current_price_inr")
    update_doc: dict = {"$set": updates}
    if previous and previous != prop.price:
        update_doc["$push"] = {
            "price_history": {"$each": [{"price": prop.price, "at": _now()}], "$slice": -HISTORY_LIMIT}
        }
    await collection.update_one({"_id": alert["_id"]}, update_doc)

    if alert.get("status") != "watching" or prop.price > alert["target_price_inr"]:
        return False

    # Claim the alert atomically so concurrent checks can't notify twice.
    claim = await collection.update_one(
        {"_id": alert["_id"], "status": "watching"},
        {"$set": {"status": "triggered", "triggered_at": _now(), "email_sent": False, "email_attempts": 0}},
    )
    if claim.modified_count != 1:
        return False

    print(f"🚨 DROP DETECTED for {prop.title}: {prop.price} <= {alert['target_price_inr']}")
    await _notify(alert, prop)
    return True


async def _retry_failed_emails() -> None:
    cursor = db["alerts"].find(
        {"status": "triggered", "email_sent": False, "email_attempts": {"$lt": MAX_EMAIL_ATTEMPTS}}
    )
    for alert in await cursor.to_list(length=None):
        last = _aware(alert.get("email_attempted_at"))
        if last and _now() - last < EMAIL_RETRY_DELAY:
            continue
        prop = await _load_property(alert["property_id"])
        if prop and email_service.is_configured:
            await _send_alert_email(alert, prop.title, alert.get("current_price_inr", prop.price))


async def evaluate_alerts(query: dict) -> int:
    """Evaluate all alerts matching `query`. Returns how many triggered."""
    alerts = await db["alerts"].find(query).to_list(length=None)
    triggered = 0
    for alert in alerts:
        try:
            triggered += await evaluate_alert(alert)
        except Exception as exc:
            print(f"Error checking property {alert.get('property_id')}: {exc}")
    return triggered


async def check_now(query: dict, min_age: timedelta = MANUAL_REFRESH_COOLDOWN) -> int:
    """Refresh from the source sites, then evaluate."""
    alerts = await db["alerts"].find(query).to_list(length=None)
    await refresh_alert_prices(alerts, min_age)
    return await evaluate_alerts(query)


# ----------------------------------------------------------------------
# Background loops
# ----------------------------------------------------------------------

async def _evaluate_loop() -> None:
    while True:
        try:
            await evaluate_alerts({"status": "watching"})
            await _retry_failed_emails()
        except Exception as e:
            print(f"❌ Error in price monitor loop: {e}")
        await asyncio.sleep(EVALUATE_INTERVAL_SECONDS)


async def _refresh_loop() -> None:
    while True:
        await asyncio.sleep(EVALUATE_INTERVAL_SECONDS)
        try:
            alerts = await db["alerts"].find({"status": "watching"}).to_list(length=None)
            await refresh_alert_prices(alerts, timedelta(minutes=settings.price_refresh_interval_minutes))
        except Exception as e:
            print(f"❌ Error in price refresh loop: {e}")


async def monitor_prices_loop():
    print("🚀 Starting Background Price Monitor Worker...")
    if not email_service.is_configured:
        print("⚠️ Email is not configured: price alert emails will not be sent.")
    await asyncio.gather(_evaluate_loop(), _refresh_loop())
