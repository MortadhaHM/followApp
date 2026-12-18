"""
AI assistant routes ("Ask MorTrack"). All require a valid JWT.

POST /ai/chat     — ask a question about your own transactions
POST /ai/reindex  — build the semantic-search index for your existing transactions
GET  /ai/status   — whether the assistant is configured and how much is indexed
"""

import logging
import time
from collections import defaultdict, deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai import agent
from app.ai.embeddings import sync_missing_embeddings
from app.ai.llm import ai_enabled
from app.core.security import get_current_user
from app.database import get_db
from app.models.transaction import Transaction
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai", tags=["ai"])

# Simple in-memory rate limit per user, enough to protect a free-tier API key.
RATE_LIMIT = 20  # requests
RATE_WINDOW = 60 * 60  # per hour
_calls: dict[str, deque] = defaultdict(deque)


def _rate_limit(user: User) -> None:
    now = time.time()
    q = _calls[str(user.id)]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You've reached the hourly limit for the assistant. Try again later.",
        )
    q.append(now)


def _require_ai() -> None:
    if not ai_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI assistant is not configured on this server.",
        )


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


class ToolUse(BaseModel):
    tool: str
    args: dict


class ChatResponse(BaseModel):
    answer: str
    tools_used: list[ToolUse]


@router.get("/status")
def ai_status(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    total = db.query(Transaction).filter(Transaction.user_id == current_user.id).count()
    indexed = 0
    if ai_enabled():
        try:
            indexed = db.execute(
                text("SELECT count(*) FROM transaction_embeddings WHERE user_id = :uid"),
                {"uid": current_user.id},
            ).scalar_one()
        except Exception:  # table missing if migration 003 hasn't run yet
            db.rollback()
    return {"enabled": ai_enabled(), "transactions": total, "indexed": indexed}


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_ai()
    if body.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="The last message must be from the user.")
    _rate_limit(current_user)

    # Make sure older transactions are searchable before answering (cheap when up to date).
    try:
        sync_missing_embeddings(db, current_user.id)
    except Exception:
        logger.exception("Embedding sync failed; continuing without fresh embeddings")
        db.rollback()

    try:
        return agent.answer(db, current_user.id, [m.model_dump() for m in body.messages])
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("AI chat failed")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The AI provider didn't respond correctly. Please try again.",
        ) from exc


@router.post("/reindex")
def reindex(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _require_ai()
    count = sync_missing_embeddings(db, current_user.id)
    return {"embedded": count}
