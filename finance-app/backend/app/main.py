"""
FastAPI application entry point.
Wires routers, CORS, and the static categories endpoint.
Run with: uvicorn app.main:app --reload
"""

from fastapi import FastAPI, Response, Depends
from fastapi.middleware.cors import CORSMiddleware

from app.core.security import get_current_user
from app.routers import ai, auth, profile, transactions, categories
from app.models.profile import UserProfile
from app.database import get_db
from sqlalchemy.orm import Session

# Predefined static defaults (fallback when user has no profile)
DEFAULT_INCOME_SOURCES = [
    "Gift",
    "Family Support",
    "Refund",
    "Selling Items",
    "Salary",
    "Freelance",
    "Other",
]

DEFAULT_EXPENSE_CATEGORIES = [
    "Food",
    "Coffee",
    "Groceries",
    "Transport",
    "Going Out",
    "Dates",
    "Friends",
    "Subscriptions",
    "Shopping",
    "Personal Care",
    "Rent",
    "Bills",
    "Phone",
    "Gifts",
    "Travel",
    "Other",
]

app = FastAPI(
    title="Personal Finance API",
    description="Phase 1 backend — auth, transactions, and adaptive onboarding",
    version="1.0.0",
)

# Allow all origins during local development (frontend on any localhost port)
app.add_middleware(
    CORSMiddleware,
    # Production: only allow the deployed Vercel frontend
    allow_origins=[
        "https://follow-app-rho.vercel.app",
        "https://mortrack.vercel.app",
        "https://mortrack-app.vercel.app",
        "http://localhost:5173",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount route modules
app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(transactions.router)
app.include_router(categories.router)
app.include_router(ai.router)


def get_categories_for_user(db: Session, current_user):
    """
    Get categories for the current user.
    If user has a profile, return personalized lists.
    Otherwise, return default static lists.
    """
    # Check if user has a profile
    profile = db.query(UserProfile).filter(UserProfile.user_id == current_user.id).first()
    if profile:
        return {
            "income_sources": profile.income_sources,
            "expense_categories": profile.categories,
        }
    else:
        return {
            "income_sources": DEFAULT_INCOME_SOURCES,
            "expense_categories": DEFAULT_EXPENSE_CATEGORIES,
        }


@app.get("/")
def root():
    """Simple health check — confirms the API is running."""
    return {"status": "ok", "message": "Personal Finance API"}


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """
    Browsers automatically request /favicon.ico.
    We don't serve a favicon in Phase 1, so return 204 to avoid noisy 404 logs.
    """
    return Response(status_code=204)
