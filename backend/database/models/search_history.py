from beanie import Document
from pydantic import Field
from datetime import datetime, timezone
from typing import List, Optional


class SearchHistory(Document):
    clerk_id: str
    location: Optional[str] = None
    bhk: Optional[str] = None
    gated: bool = False
    pet: bool = False
    parking: bool = False
    property_ids: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "search_history"
        indexes = [
            "clerk_id",
            "created_at",
        ]
