"""
The RAG index: one embedding per transaction, stored in Postgres with pgvector.

Each transaction is turned into a short natural-language "document"
(type, amount, category, date, description, tags) and embedded. Questions are
embedded the same way and matched by cosine distance, so "that birthday present
for my sister" finds a row described as "cadeau anniversaire Sarra" even with no
shared keywords.
"""

import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.llm import ai_enabled, embed_texts, to_pgvector
from app.database import SessionLocal
from app.models.transaction import Transaction

logger = logging.getLogger(__name__)

BATCH_SIZE = 50


def transaction_document(tx: Transaction) -> str:
    """The text that gets embedded for one transaction."""
    parts = [
        f"{tx.type.value if hasattr(tx.type, 'value') else tx.type} of {tx.amount} DT",
        f"category: {tx.category_or_source}",
        f"date: {tx.date.isoformat()}",
    ]
    if tx.description:
        parts.append(f"description: {tx.description}")
    if tx.tags:
        parts.append(f"tags: {tx.tags}")
    return "; ".join(parts)


def upsert_embeddings(db: Session, transactions: list[Transaction]) -> int:
    """Embed and store (insert or replace) the given transactions. Returns the count."""
    done = 0
    for start in range(0, len(transactions), BATCH_SIZE):
        batch = transactions[start : start + BATCH_SIZE]
        docs = [transaction_document(tx) for tx in batch]
        vectors = embed_texts(docs)
        for tx, doc, vec in zip(batch, docs, vectors):
            db.execute(
                text(
                    """
                    INSERT INTO transaction_embeddings (transaction_id, user_id, content, embedding, updated_at)
                    VALUES (:tid, :uid, :content, CAST(:emb AS vector), now())
                    ON CONFLICT (transaction_id) DO UPDATE
                    SET content = EXCLUDED.content,
                        embedding = EXCLUDED.embedding,
                        updated_at = now()
                    """
                ),
                {"tid": tx.id, "uid": tx.user_id, "content": doc, "emb": to_pgvector(vec)},
            )
        db.commit()
        done += len(batch)
    return done


def sync_missing_embeddings(db: Session, user_id: UUID) -> int:
    """Embed every transaction of this user that has no embedding yet (backfill)."""
    rows = (
        db.query(Transaction)
        .filter(Transaction.user_id == user_id)
        .filter(
            text(
                """
                NOT EXISTS (
                    SELECT 1 FROM transaction_embeddings e
                    WHERE e.transaction_id = transactions.id
                )
                """
            )
        )
        .all()
    )
    return upsert_embeddings(db, rows)


def embed_transaction_background(transaction_id: UUID) -> None:
    """
    Called as a FastAPI BackgroundTask after a create/update, so saving a
    transaction is never slowed down or broken by the AI provider.
    """
    if not ai_enabled():
        return
    db = SessionLocal()
    try:
        tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
        if tx:
            upsert_embeddings(db, [tx])
    except Exception:  # noqa: BLE001 — best effort, never crash the request
        logger.exception("Failed to embed transaction %s", transaction_id)
        db.rollback()
    finally:
        db.close()
