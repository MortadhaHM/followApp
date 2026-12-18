# Ask MorTrack: technical documentation

Ask MorTrack is the AI assistant inside [MorTrack](https://mortrack.vercel.app). A logged-in user asks a question about their own money in plain language, in English or French for example, and gets an answer computed from their own transactions.

| | |
|---|---|
| Live since | 18 December 2026 |
| First release | commit `dfd654d` |
| Frontend | React (Vite) on Vercel |
| Backend | FastAPI on Render |
| Database | PostgreSQL with pgvector, on Supabase |
| Chat model | `gemini-3.5-flash-lite` |
| Embedding model | `gemini-embedding-001`, cut to 768 dimensions |

**Contents:** [How a question is answered](#1-how-a-question-is-answered) · [The agent](#2-the-agent) · [Semantic search (RAG)](#3-semantic-search-rag) · [Security](#4-security) · [API](#5-api) · [Configuration](#6-configuration) · [Run it locally](#7-run-it-locally) · [Tests](#8-tests) · [Deployment](#9-deployment) · [Problems found and fixed](#10-problems-found-and-fixed) · [Design decisions](#11-design-decisions) · [Known limits](#12-known-limits)

---

## 1. How a question is answered

```mermaid
sequenceDiagram
    participant U as User (React chat)
    participant A as FastAPI /ai/chat
    participant M as Gemini
    participant D as PostgreSQL + pgvector
    U->>A: question + JWT
    A->>A: check login, rate limit
    A->>D: embed any transaction not indexed yet
    A->>M: question + 6 tool descriptions
    M-->>A: call get_summary(start, end)
    A->>D: SQL filtered by the user's id
    D-->>A: totals
    A->>M: tool result as JSON
    M-->>A: final answer
    A-->>U: answer + list of tools used
```

Two ideas do the work:

- **Tool calling.** The model never touches the database. It can only ask the backend to run one of six functions, and the backend decides what each function does.
- **RAG (retrieval-augmented generation).** For vague questions, the backend finds the transactions closest in meaning to the question and gives them to the model.

Example: "Find the gift for my sister" makes the model call `semantic_search`, which finds a transaction described as "Birthday gift for my sister - a perfume". The answer then gives its date, category and amount.

## 2. The agent

Code: `finance-app/backend/app/ai/agent.py`

The loop:

1. Send the system prompt, the recent chat history and the tool schemas to the model.
2. If the model asks for tools, run them, add the results to the conversation and go back to step 1.
3. If it answers in text, return that text with the list of tools used.
4. Stop after 5 rounds (`AI_MAX_TOOL_STEPS`) and ask the user for a narrower question.

Temperature is 0.2, to keep answers consistent.

### The six tools

Code: `finance-app/backend/app/ai/tools.py`. All of them are read-only.

| Tool | What it returns |
|---|---|
| `get_summary` | Income, expenses, net balance and counts for a date range |
| `breakdown_by_category` | Totals per category with each one's share, largest first |
| `monthly_trend` | Month-by-month totals for the last 1 to 24 months, optionally for one category |
| `find_transactions` | Individual transactions, filtered by date, type, category, amount or keyword |
| `semantic_search` | The transactions closest in meaning to a sentence |
| `list_categories` | The user's own category names, to map their wording to the exact name |

If the model sends invalid arguments, such as a malformed date, the error goes back to the model as a tool result so it can correct itself.

## 3. Semantic search (RAG)

Code: `finance-app/backend/app/ai/embeddings.py` and `llm.py`

**Indexing.** Each transaction becomes one short text, for example:

```
expense of 85.00 DT; category: Gifts; date: 2026-12-17; description: Birthday gift for my sister - a perfume
```

That text is turned into a vector (an embedding) and stored in the `transaction_embeddings` table, created by Alembic migration `003`.

| Column | Purpose |
|---|---|
| `transaction_id` | Primary key. Deleting the transaction deletes its embedding |
| `user_id` | Used to filter every search |
| `content` | The text that was embedded |
| `embedding` | `vector(768)` |
| `updated_at` | Last refresh |

**Keeping it up to date.** A new or edited transaction is embedded in a FastAPI background task, so saving stays fast and still works if the AI provider is down. Transactions that have no embedding yet are indexed in batches of 50 before the next question is answered.

**Searching.** The question is embedded the same way, and PostgreSQL ranks the user's transactions by cosine distance (`<=>`). An HNSW index is available to speed this up as the table grows.

**Why 768 dimensions.** `gemini-embedding-001` returns 3,072 values, but pgvector's HNSW index on the `vector` type accepts at most 2,000. The model is trained so that the first values carry most of the meaning, so the backend keeps the first 768 and normalizes them again.

## 4. Security

| Risk | Protection |
|---|---|
| Reading another user's data | The user id comes from the JWT on the server. It is not a tool argument, so the model cannot change it |
| The model running harmful SQL | The model never writes SQL. It picks from six read-only functions |
| Instructions hidden in a transaction description | The system prompt says to treat descriptions as data. Even if that failed, the tools could only read the same user's data |
| Invented numbers | The prompt requires every figure to come from a tool result, and the interface shows which tools were used |
| Abuse and cost | 20 questions per user per hour, 4,000 characters per message, 12 messages of history sent to the model |
| HTML injection in the chat | Answers are rendered as text by React. Only `**bold**` is converted, without raw HTML |
| Leaked API key | The key lives in `.env` (ignored by Git) and in Render's environment settings. It is never sent to the browser |

The text of matching transactions is sent to the AI provider in order to answer. With a free API tier, check the provider's data-use terms before storing anything sensitive.

## 5. API

All routes need a valid JWT.

| Route | Purpose |
|---|---|
| `GET /ai/status` | Whether the assistant is configured, number of transactions, number indexed |
| `POST /ai/chat` | Ask a question |
| `POST /ai/reindex` | Index any transaction that is missing |

```json
POST /ai/chat
{ "messages": [{ "role": "user", "content": "How much did I spend this month?" }] }

200 OK
{
  "answer": "You spent **131.50 DT** this month.",
  "tools_used": [
    { "tool": "get_summary", "args": { "start_date": "2026-12-01", "end_date": "2026-12-18" } }
  ]
}
```

| Error | Meaning |
|---|---|
| 401 | Not logged in |
| 429 | Hourly question limit reached |
| 502 | The AI provider failed or timed out |
| 503 | `LLM_API_KEY` is not set |

## 6. Configuration

Set in `finance-app/backend/.env` locally and in Render's environment settings in production. Only the key is required.

| Variable | Default |
|---|---|
| `LLM_API_KEY` | empty, which turns the assistant off |
| `LLM_MODEL` | `gemini-3.5-flash-lite` |
| `LLM_BASE_URL` | Gemini's OpenAI-compatible endpoint |
| `EMBEDDING_MODEL` | `gemini-embedding-001` |

The backend uses the OpenAI-compatible API format, so another provider can be used by changing these variables. Changing the embedding model also means re-embedding every transaction, because vectors from different models cannot be compared.

## 7. Run it locally

You need Python, Node.js, Docker and a free key from [Google AI Studio](https://aistudio.google.com/apikey). Commands are for PowerShell.

Start a throwaway PostgreSQL with pgvector:

```powershell
docker run -d --name mortrack-pgvector -e POSTGRES_PASSWORD=test -e POSTGRES_DB=mortrack_test -p 5433:5432 pgvector/pgvector:pg16
```

Copy `finance-app/backend/.env.example` to `.env`, set `LLM_API_KEY` and `SECRET_KEY`, and set:

```
DATABASE_URL=postgresql://postgres:test@localhost:5433/mortrack_test
```

Backend, from `finance-app/backend` with the virtual environment active:

```powershell
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --port 8000
```

Frontend, from `finance-app/frontend`:

```powershell
npm install
npm run dev
```

Open http://localhost:5173, create an account, add a few transactions and click **Ask MorTrack**.

## 8. Tests

```powershell
pip install pytest
$env:TEST_DATABASE_URL = "postgresql://postgres:test@localhost:5433/mortrack_test"
pytest
```

There are 8 tests. They use a fake model that replays scripted answers, so they are free, fast and give the same result every time.

- **4 agent tests:** tools run and their results go back to the model, the loop stops after 5 rounds, history is trimmed, broken JSON from the model is handled.
- **4 database tests:** totals only count the user's own rows, categories are sorted by total, filters and bad arguments behave, semantic search never returns another user's rows. Without `TEST_DATABASE_URL` these are skipped.

Manual checks with the real model on test data, where the right answers were known:

| Question | Answer | Time |
|---|---|---|
| How much did I spend this month? | 131.50 DT | 5 s |
| Find the gift for my sister | The perfume, 85.00 DT | 4 s |
| Combien j'ai dépensé en café ? | 4.00 DT, in French | 2 s |

## 9. Deployment

A push to `main` deploys both sides:

- **Vercel** builds and publishes the frontend.
- **Render** starts the backend with `alembic upgrade head && uvicorn ...`, so new migrations reach the production database automatically. A migration must therefore be safe to run before it is pushed.

Without `LLM_API_KEY`, the rest of the app works normally and the chat says the assistant is not configured.

## 10. Problems found and fixed

| Problem | Cause | Fix |
|---|---|---|
| Batch indexing crashed | Gemini returns no index for the first embedding of a batch, and the code sorted by that index | Treat a missing index as 0 |
| HTTP 400 after a tool call | Recent Gemini models attach a "thought signature" to tool calls and expect it back. The code dropped it, which is the likely cause: the error did not return after the fix | Send provider-specific fields back with each tool call |
| Errors and waits of over a minute | `gemini-3.8-flash` was overloaded, then `gemini-3.5-flash` timed out | Switched to `gemini-3.5-flash-lite`, with a 30-second timeout and 2 retries |
| `**` shown in answers | The chat displayed plain text | Render bold text safely in React |
| No pgvector in the local Windows PostgreSQL | The extension was not installed | Use the `pgvector/pgvector:pg16` Docker image for tests |
| Risk of the backend failing on a fresh install | Newer SQLAlchemy versions map `postgresql://` to a driver that is not installed | Name the installed driver explicitly in `config.py` |

## 11. Design decisions

**Tool calling instead of text-to-SQL.** Letting a model write SQL is more flexible, but a wrong join gives a wrong number and access control becomes harder. Fixed functions can be tested and always filter by user. The cost is that a new type of question may need a new tool.

**pgvector instead of a separate vector database.** Embeddings sit next to the transactions, so one database handles joins, user filtering and cascading deletes.

**Exact tools first, semantic search second.** Totals come from SQL aggregates. Vector search only finds transactions and is not used to add up money.

**A lite model.** The model only chooses tools and writes a short answer, while the database does the calculations. In these tests the lite model was accurate and much faster.

## 12. Known limits

- The free Gemini tier has a daily request limit, and each question uses at least two requests.
- The hourly limit per user is kept in memory. It resets when the backend restarts and would not be shared between several servers.
- Render's free plan sleeps when idle, so the first request can take a minute.
- Answers arrive all at once, not word by word.
- There is no automated check of answer quality yet, only the tests and manual checks above.
- The Power BI report on `/analytics` is a separate demo. It uses the visitor's Power BI login and does not filter by MorTrack user.

**Possible next steps:** a set of questions with known answers to measure accuracy, streaming answers, and a shared store such as Redis for the rate limit.
