"""
Add pgvector extension and transaction_embeddings table for the AI assistant's
semantic search (RAG).

Revision ID: 003
Revises: 002
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Keep in sync with settings.EMBEDDING_DIM.
EMBEDDING_DIM = 768


def upgrade() -> None:
    # Supabase ships pgvector; this just enables it for the database.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        f"""
        CREATE TABLE transaction_embeddings (
            transaction_id UUID PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
            user_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            content        TEXT NOT NULL,
            embedding      vector({EMBEDDING_DIM}) NOT NULL,
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_transaction_embeddings_user_id ON transaction_embeddings (user_id)")
    # HNSW index for fast approximate cosine-distance search.
    op.execute(
        "CREATE INDEX ix_transaction_embeddings_hnsw ON transaction_embeddings "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS transaction_embeddings")
