"""
Price helpers shared by the alerts API, the price monitor and notifications.

All prices are plain rupees, the same unit as `Property.price`.
"""
import re
from typing import Optional

_UNITS = {
    "k": 1_000,
    "l": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "cr": 10_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}

_PRICE_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l|k)?(?![a-z])", re.IGNORECASE)


def parse_inr(value) -> float:
    """Convert '₹45K', '₹1.2 L/mo', '₹1.5 Cr', '45,000' or 45000 to rupees. Returns 0.0 if unreadable."""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    match = _PRICE_RE.search(str(value))
    if not match:
        return 0.0
    number = float(match.group(1).replace(",", ""))
    unit = (match.group(2) or "").lower()
    return number * _UNITS.get(unit, 1)


def format_inr(value: Optional[float]) -> str:
    """Format rupees for display. Keeps enough precision that a 5% drop stays visible."""
    amount = float(value or 0)
    if amount >= 10_000_000:
        return f"₹{amount / 10_000_000:.2f} Cr"
    if amount >= 100_000:
        return f"₹{amount / 100_000:.2f} L"
    digits = str(int(round(amount)))
    if len(digits) <= 3:
        return f"₹{digits}"
    return f"₹{digits[:-3]},{digits[-3:]}"


def matches_display_price(display: str, amount: float) -> bool:
    """True if `display` is the rounded form of `amount` that the frontend's formatPrice() produces."""
    shown = parse_inr(display)
    if shown <= 0 or amount <= 0:
        return False
    if amount >= 10_000_000:
        tolerance = 500_000
    elif amount >= 100_000:
        tolerance = 5_000
    elif amount >= 1_000:
        tolerance = 500
    else:
        tolerance = 0.5
    return abs(shown - amount) <= tolerance


def target_fields(original: float, percentage: float) -> dict:
    """All stored fields that derive from the baseline price and target percentage."""
    saving = original * percentage / 100
    target = original - saving
    return {
        "original_price_inr": original,
        "target_percentage": percentage,
        "target_price_inr": target,
        "alertTarget": format_inr(target),
        "saveAmount": f"{format_inr(saving)} ({percentage:g}%)",
    }
