"""
Tool tests against a real Postgres + pgvector. Skipped unless TEST_DATABASE_URL is set, e.g.:

    TEST_DATABASE_URL=postgresql://postgres@localhost:5433/finance_test alembic upgrade head
    TEST_DATABASE_URL=postgresql://postgres@localhost:5433/finance_test pytest
"""

import os
import uuid
from datetime import date

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs TEST_DATABASE_URL")


@pytest.fixture
def db(monkeypatch):
    from app.ai import llm
    from app.database import SessionLocal
    from tests.fakes import FakeClient

    monkeypatch.setattr(llm, "get_client", lambda: FakeClient([]))
    session = SessionLocal()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def users(db):
    from app.models.transaction import Transaction, TransactionType
    from app.models.user import User

    me = User(id=uuid.uuid4(), email=f"me-{uuid.uuid4().hex[:6]}@t.io", hashed_password="x")
    other = User(id=uuid.uuid4(), email=f"other-{uuid.uuid4().hex[:6]}@t.io", hashed_password="x")
    db.add_all([me, other])
    db.flush()
    rows = [
        (me, "expense", 30, "Food", "pizza with friends", date(2026, 11, 3)),
        (me, "expense", 120, "Gifts", "birthday present for my sister", date(2026, 11, 10)),
        (me, "expense", 15, "Coffee", "espresso", date(2026, 11, 12)),
        (me, "income", 900, "Salary", "november salary", date(2026, 11, 1)),
        (me, "expense", 50, "Food", "groceries", date(2026, 10, 5)),
        (other, "expense", 9999, "Food", "someone else's birthday present", date(2026, 11, 10)),
    ]
    for user, t, amt, cat, desc, d in rows:
        db.add(Transaction(user_id=user.id, type=TransactionType(t), amount=amt, category_or_source=cat, description=desc, date=d))
    db.commit()
    yield me, other
    db.query(Transaction).filter(Transaction.user_id.in_([me.id, other.id])).delete()
    db.query(User).filter(User.id.in_([me.id, other.id])).delete()
    db.commit()


NOV = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


def test_summary_is_scoped_to_user(db, users):
    from app.ai.tools import run_tool

    me, _ = users
    out = run_tool(db, me.id, "get_summary", NOV)
    assert out["total_expenses"] == 165.0
    assert out["total_income"] == 900.0
    assert out["net"] == 735.0


def test_breakdown_orders_by_total(db, users):
    from app.ai.tools import run_tool

    me, _ = users
    cats = run_tool(db, me.id, "breakdown_by_category", NOV)["categories"]
    assert [c["category"] for c in cats] == ["Gifts", "Food", "Coffee"]
    assert cats[0]["share_pct"] == round(100 * 120 / 165, 1)


def test_find_transactions_keyword_and_bad_args(db, users):
    from app.ai.tools import run_tool

    me, _ = users
    out = run_tool(db, me.id, "find_transactions", {"keyword": "PIZZA"})
    assert out["total_matches"] == 1
    assert run_tool(db, me.id, "find_transactions", {"start_date": "last week"})["error"].startswith("start_date")
    assert "Unknown tool" in run_tool(db, me.id, "drop_table", {})["error"]


def test_semantic_search_never_leaks_other_users(db, users):
    from app.ai.embeddings import sync_missing_embeddings
    from app.ai.tools import run_tool

    me, other = users
    assert sync_missing_embeddings(db, me.id) == 5
    assert sync_missing_embeddings(db, other.id) == 1
    assert sync_missing_embeddings(db, me.id) == 0  # already indexed

    out = run_tool(db, me.id, "semantic_search", {"query": "birthday present", "limit": 3})
    top = out["transactions"][0]
    assert top["description"] == "birthday present for my sister"
    assert all(t["amount"] != 9999 for t in out["transactions"])
