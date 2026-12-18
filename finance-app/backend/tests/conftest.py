"""
Test setup. Settings need DATABASE_URL and SECRET_KEY at import time, so give
safe defaults here. DB-backed tests run only when TEST_DATABASE_URL points to a
throwaway Postgres with pgvector, already migrated (alembic upgrade head).
"""

import os

os.environ.setdefault("DATABASE_URL", os.environ.get("TEST_DATABASE_URL", "postgresql://localhost/unused"))
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("LLM_API_KEY", "test-key")
