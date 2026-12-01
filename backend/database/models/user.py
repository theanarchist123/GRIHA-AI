from beanie import Document
from pydantic import Field
from datetime import datetime, timezone
from typing import Optional

class User(Document):
    clerk_id: str = Field(..., description="Unique Clerk user ID")
    email: str
    name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    onboarding_completed: bool = Field(default=False)
    plan: str = Field(default="free", description="free or pro")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "users"
        indexes = [
            "clerk_id",
            "email",
        ]
