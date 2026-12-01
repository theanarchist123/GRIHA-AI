from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from database.models.user import User

router = APIRouter(prefix="/api/auth", tags=["Auth"])


class UserSyncRequest(BaseModel):
    clerk_id: str
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    onboarding_completed: Optional[bool] = None


class OnboardingCompleteRequest(BaseModel):
    clerk_id: str
    email: Optional[str] = None
    name: Optional[str] = None


@router.post("/sync-user")
async def sync_user(req: UserSyncRequest):
    """
    Called by frontend after login or onboarding.
    Creates or updates the user in MongoDB.
    """
    user = await User.find_one(User.clerk_id == req.clerk_id)
    full_name = " ".join(part for part in [req.first_name, req.last_name] if part).strip() or req.email.split("@")[0]

    if user:
        user.email = req.email
        user.name = full_name or user.name
        user.first_name = req.first_name
        user.last_name = req.last_name
        if req.phone:
            user.phone = req.phone
        if req.onboarding_completed is True:
            user.onboarding_completed = True
        await user.save()
        return {
            "status": "updated",
            "user": str(user.id),
            "onboarding_completed": bool(user.onboarding_completed),
        }
    else:
        new_user = User(
            clerk_id=req.clerk_id,
            email=req.email,
            name=full_name,
            first_name=req.first_name,
            last_name=req.last_name,
            phone=req.phone,
            onboarding_completed=bool(req.onboarding_completed),
        )
        await new_user.insert()
        return {
            "status": "created",
            "user": str(new_user.id),
            "onboarding_completed": bool(new_user.onboarding_completed),
        }


@router.get("/status/{clerk_id}")
async def get_auth_status(clerk_id: str):
    """Check whether a user exists in MongoDB and has completed onboarding."""
    user = await User.find_one(User.clerk_id == clerk_id)
    if not user:
        return {"status": "not_found", "exists": False, "onboarding_completed": False}
    return {
        "status": "success",
        "exists": True,
        "onboarding_completed": bool(user.onboarding_completed),
    }


@router.post("/complete-onboarding")
async def complete_onboarding(req: OnboardingCompleteRequest):
    """Mark a user's onboarding as completed."""
    user = await User.find_one(User.clerk_id == req.clerk_id)
    if not user:
        user = User(
            clerk_id=req.clerk_id,
            email=req.email or f"{req.clerk_id}@clerk.local",
            name=req.name or "Home Seeker",
            onboarding_completed=True,
        )
        await user.insert()
    else:
        user.onboarding_completed = True
        await user.save()
    return {"status": "success", "onboarding_completed": True}