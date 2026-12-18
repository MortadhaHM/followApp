"""
Tools the model may call. This is the guardrail layer:

- The model never writes SQL. It can only pick one of these functions and fill
  in typed arguments (validated below).
- Every query is filtered by the logged-in user's id, which comes from the JWT,
  never from the model. A prompt-injected "show me user X's data" cannot work.
- Everything is read-only, and result sizes are capped.
"""

from datetime import date
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from app.ai.llm import embed_texts, to_pgvector
from app.models.profile import UserProfile
from app.models.transaction import Transaction, TransactionType

MAX_ROWS = 25

# ── JSON schemas sent to the model (OpenAI "tools" format) ────────────────────

_DATE_RANGE = {
    "start_date": {"type": "string", "description": "Inclusive start, YYYY-MM-DD."},
    "end_date": {"type": "string", "description": "Inclusive end, YYYY-MM-DD."},
}

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "get_summary",
            "description": "Total income, total expenses, net balance and number of transactions for a date range.",
            "parameters": {"type": "object", "properties": {**_DATE_RANGE}, "required": ["start_date", "end_date"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "breakdown_by_category",
            "description": "Totals per expense category (or per income source) for a date range, largest first, with share of total.",
            "parameters": {
                "type": "object",
                "properties": {
                    **_DATE_RANGE,
                    "type": {"type": "string", "enum": ["expense", "income"], "description": "Default expense."},
                },
                "required": ["start_date", "end_date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "monthly_trend",
            "description": "Month-by-month totals for the last N months, optionally for one category. Use for trends and month-over-month comparisons.",
            "parameters": {
                "type": "object",
                "properties": {
                    "months": {"type": "integer", "description": "How many months back, 1-24. Default 6."},
                    "type": {"type": "string", "enum": ["expense", "income"], "description": "Default expense."},
                    "category": {"type": "string", "description": "Exact category or income source name. Optional."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_transactions",
            "description": "List individual transactions with exact filters (dates, type, category, amount range, keyword in description/tags).",
            "parameters": {
                "type": "object",
                "properties": {
                    **_DATE_RANGE,
                    "type": {"type": "string", "enum": ["expense", "income"]},
                    "category": {"type": "string", "description": "Exact category or income source name."},
                    "min_amount": {"type": "number"},
                    "max_amount": {"type": "number"},
                    "keyword": {"type": "string", "description": "Case-insensitive text to find in description or tags."},
                    "sort": {"type": "string", "enum": ["newest", "oldest", "largest"], "description": "Default newest."},
                    "limit": {"type": "integer", "description": "1-25, default 10."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "semantic_search",
            "description": (
                "Find transactions by MEANING using vector similarity over their descriptions, "
                "categories and tags. Use when the user describes something vaguely or in other words "
                "(e.g. 'the gift for my mom', 'that trip to the beach') and exact filters would miss it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for, in natural language."},
                    **_DATE_RANGE,
                    "limit": {"type": "integer", "description": "1-25, default 8."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_categories",
            "description": "The user's own expense categories and income sources, to map their wording to exact names.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


# ── helpers ───────────────────────────────────────────────────────────────────


class ToolError(ValueError):
    """Bad arguments from the model; the message is sent back so it can retry."""


def _date(value: Any, name: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ToolError(f"{name} must be YYYY-MM-DD, got {value!r}") from exc


def _type(value: Any, default: str | None = None) -> TransactionType | None:
    value = value or default
    if value is None:
        return None
    if value not in ("expense", "income"):
        raise ToolError("type must be 'expense' or 'income'")
    return TransactionType(value)


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value if value is not None else default)))
    except (TypeError, ValueError):
        return default


def _money(value: Decimal | float | None) -> float:
    return round(float(value or 0), 2)


def _row(tx: Transaction) -> dict:
    return {
        "date": tx.date.isoformat(),
        "type": tx.type.value,
        "amount": _money(tx.amount),
        "category": tx.category_or_source,
        "description": tx.description,
        "tags": tx.tags,
    }


def _scoped(db: Session, user_id: UUID, start: date | None, end: date | None):
    q = db.query(Transaction).filter(Transaction.user_id == user_id)
    if start:
        q = q.filter(Transaction.date >= start)
    if end:
        q = q.filter(Transaction.date <= end)
    return q


def _month_start(d: date, back: int) -> date:
    y, m = d.year, d.month - back
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


# ── tool implementations ──────────────────────────────────────────────────────


def get_summary(db: Session, user_id: UUID, args: dict) -> dict:
    start, end = _date(args.get("start_date"), "start_date"), _date(args.get("end_date"), "end_date")
    rows = (
        _scoped(db, user_id, start, end)
        .with_entities(Transaction.type, func.sum(Transaction.amount), func.count(Transaction.id))
        .group_by(Transaction.type)
        .all()
    )
    totals = {t.value: (_money(s), c) for t, s, c in rows}
    income, n_in = totals.get("income", (0.0, 0))
    expense, n_out = totals.get("expense", (0.0, 0))
    return {
        "start_date": str(start),
        "end_date": str(end),
        "total_income": income,
        "total_expenses": expense,
        "net": round(income - expense, 2),
        "income_count": n_in,
        "expense_count": n_out,
        "currency": "DT",
    }


def breakdown_by_category(db: Session, user_id: UUID, args: dict) -> dict:
    start, end = _date(args.get("start_date"), "start_date"), _date(args.get("end_date"), "end_date")
    tx_type = _type(args.get("type"), "expense")
    rows = (
        _scoped(db, user_id, start, end)
        .filter(Transaction.type == tx_type)
        .with_entities(Transaction.category_or_source, func.sum(Transaction.amount), func.count(Transaction.id))
        .group_by(Transaction.category_or_source)
        .order_by(func.sum(Transaction.amount).desc())
        .all()
    )
    grand = sum(_money(s) for _, s, _ in rows) or 1.0
    return {
        "type": tx_type.value,
        "start_date": str(start),
        "end_date": str(end),
        "categories": [
            {"category": c, "total": _money(s), "count": n, "share_pct": round(100 * _money(s) / grand, 1)}
            for c, s, n in rows
        ],
    }


def monthly_trend(db: Session, user_id: UUID, args: dict) -> dict:
    months = _int(args.get("months"), 6, 1, 24)
    tx_type = _type(args.get("type"), "expense")
    start = _month_start(date.today(), months - 1)
    month_col = func.date_trunc("month", Transaction.date)
    q = _scoped(db, user_id, start, None).filter(Transaction.type == tx_type)
    if args.get("category"):
        q = q.filter(Transaction.category_or_source == args["category"])
    rows = (
        q.with_entities(month_col, func.sum(Transaction.amount), func.count(Transaction.id))
        .group_by(month_col)
        .order_by(month_col)
        .all()
    )
    by_month = {m.strftime("%Y-%m"): (_money(s), n) for m, s, n in rows}
    series = []
    for i in range(months - 1, -1, -1):
        key = _month_start(date.today(), i).strftime("%Y-%m")
        total, count = by_month.get(key, (0.0, 0))
        series.append({"month": key, "total": total, "count": count})
    return {"type": tx_type.value, "category": args.get("category"), "months": series}


def find_transactions(db: Session, user_id: UUID, args: dict) -> dict:
    start, end = _date(args.get("start_date"), "start_date"), _date(args.get("end_date"), "end_date")
    q = _scoped(db, user_id, start, end)
    if args.get("type"):
        q = q.filter(Transaction.type == _type(args["type"]))
    if args.get("category"):
        q = q.filter(Transaction.category_or_source == args["category"])
    if args.get("min_amount") is not None:
        q = q.filter(Transaction.amount >= Decimal(str(args["min_amount"])))
    if args.get("max_amount") is not None:
        q = q.filter(Transaction.amount <= Decimal(str(args["max_amount"])))
    if args.get("keyword"):
        like = f"%{args['keyword']}%"
        q = q.filter(or_(Transaction.description.ilike(like), Transaction.tags.ilike(like)))
    sort = args.get("sort") or "newest"
    order = {
        "newest": [Transaction.date.desc(), Transaction.created_at.desc()],
        "oldest": [Transaction.date.asc(), Transaction.created_at.asc()],
        "largest": [Transaction.amount.desc()],
    }.get(sort, [Transaction.date.desc()])
    limit = _int(args.get("limit"), 10, 1, MAX_ROWS)
    total_matches = q.count()
    rows = q.order_by(*order).limit(limit).all()
    return {"total_matches": total_matches, "returned": len(rows), "transactions": [_row(t) for t in rows]}


def semantic_search(db: Session, user_id: UUID, args: dict) -> dict:
    query = (args.get("query") or "").strip()
    if not query:
        raise ToolError("query is required")
    start, end = _date(args.get("start_date"), "start_date"), _date(args.get("end_date"), "end_date")
    limit = _int(args.get("limit"), 8, 1, MAX_ROWS)
    [vec] = embed_texts([query])
    sql = """
        SELECT t.date, t.type, t.amount, t.category_or_source, t.description, t.tags,
               1 - (e.embedding <=> CAST(:qv AS vector)) AS similarity
        FROM transaction_embeddings e
        JOIN transactions t ON t.id = e.transaction_id
        WHERE e.user_id = :uid
          AND (CAST(:start AS date) IS NULL OR t.date >= CAST(:start AS date))
          AND (CAST(:end AS date) IS NULL OR t.date <= CAST(:end AS date))
        ORDER BY e.embedding <=> CAST(:qv AS vector)
        LIMIT :lim
    """
    rows = db.execute(
        text(sql), {"qv": to_pgvector(vec), "uid": user_id, "start": start, "end": end, "lim": limit}
    ).all()
    return {
        "query": query,
        "note": "Ranked by similarity; low-similarity rows may be unrelated, judge before using them.",
        "transactions": [
            {
                "date": r.date.isoformat(),
                "type": getattr(r.type, "value", r.type),
                "amount": _money(r.amount),
                "category": r.category_or_source,
                "description": r.description,
                "tags": r.tags,
                "similarity": round(float(r.similarity), 3),
            }
            for r in rows
        ],
    }


def list_categories(db: Session, user_id: UUID, args: dict) -> dict:
    profile = db.query(UserProfile).filter(UserProfile.user_id == user_id).first()
    used = [
        c
        for (c,) in db.query(Transaction.category_or_source)
        .filter(Transaction.user_id == user_id)
        .distinct()
        .all()
    ]
    return {
        "expense_categories": list(profile.categories) if profile else [],
        "income_sources": list(profile.income_sources) if profile else [],
        "names_used_in_transactions": sorted(used),
    }


TOOLS: dict[str, Callable[[Session, UUID, dict], dict]] = {
    "get_summary": get_summary,
    "breakdown_by_category": breakdown_by_category,
    "monthly_trend": monthly_trend,
    "find_transactions": find_transactions,
    "semantic_search": semantic_search,
    "list_categories": list_categories,
}


def run_tool(db: Session, user_id: UUID, name: str, args: dict) -> dict:
    """Dispatch one tool call. Errors are returned to the model, not raised."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"Unknown tool {name!r}"}
    try:
        return fn(db, user_id, args or {})
    except ToolError as exc:
        return {"error": str(exc)}
