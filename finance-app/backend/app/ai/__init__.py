"""
AI assistant package ("Ask MorTrack").

llm.py         — OpenAI-compatible client + embeddings (provider set by env vars)
embeddings.py  — keeps pgvector embeddings of transactions in sync (the RAG index)
tools.py       — read-only, user-scoped functions the model is allowed to call
agent.py       — the tool-calling loop that answers a question
"""
