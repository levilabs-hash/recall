# Recall

Recall is a **persistent-memory AI sales agent** for the Sibyl Labs Hackathon.

Ordinary chatbots forget the customer when the thread ends. Sales teams cannot run real accounts that way: a billing dispute, a channel preference, or an open issue has to survive the next conversation. Recall stores those facts in **Sibyl Memory** (local SQLite via the official `sibyl-memory-client` SDK). A new session starts with an empty chat and the same customer identity. Recall retrieves Sibyl entities, shows them, and **changes the offer in code** — not only in the model prompt.

If you delete the Sibyl database, the agent cannot apply the recovery policy. Memory is load-bearing.

## The problem

Chat history is session-scoped. It is not an account record. A judge can click **New session** and watch the transcript disappear. That is intentional. What must not disappear is customer context that changes a commercial decision.

## How persistent memory solves it

1. Session A writes structured entities (`dispute`, `preference`, `customer` profile) and a journal event through documented SDK methods: `set_entity`, `set_state`, `write_event`.
2. Session B calls `get_entity`, `get_state`, `read_events`, and `search_entities` for that customer tenant (`set_tenant`).
3. `choose_offer` in Python selects Growth (`growth-499`) or recovery Starter (`recovery-starter-199`). Slack preference adjusts onboarding copy. The LLM may explain; it cannot pick a different SKU.

## Where Sibyl memory is written and retrieved

All persistence goes through `CustomerMemory` in `app/memory.py` (official `sibyl-memory-client` only):

| Direction | Code path | SDK calls |
| --- | --- | --- |
| **Write** | `SalesAgent.handle` / `handle_events` → `CustomerMemory.persist_turn` | `set_tenant`, `set_entity` (`customer`/`profile`, optional `dispute`/`open`, `preference`/`primary`), `set_state` (`deal`), `write_event` |
| **Retrieve** | Every turn and account snapshot → `CustomerMemory.retrieve` | `set_tenant`, `get_entity`, `get_state`, `read_events`, `search_entities` |

On-disk store: `MemoryClient.local` — default `~/.sibyl-memory/memory.db`, or `SIBYL_MEMORY_DB_PATH`. Chat transcripts are not stored in Sibyl.

## Architecture

```
Browser UI  →  FastAPI  →  SalesAgent  →  Sibyl MemoryClient (only persistence)
                              ↓
                         OpenAI (optional wording)
```

- Chat history lives in the browser only.
- Customer memory lives only in Sibyl (`MemoryClient.local`, default `~/.sibyl-memory/memory.db`).
- No app database, Redis, or localStorage for customer facts.

## Run locally

Python 3.10+ (3.12 used in development).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
$env:PYTHONPATH = (Get-Location).Path
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000

Optional Sibyl CLI (credentials at `~/.sibyl-memory/credentials.json`). The SDK still runs locally without it:

```powershell
sibyl init
sibyl status
```

## Environment

From [`.env.example`](.env.example):

| Variable | Required | Purpose |
| --- | --- | --- |
| `OPENAI_API_KEY` | No | Natural-language replies. Offer SKU is chosen without a key. |
| `OPENAI_MODEL` | No | Defaults to `gpt-4o-mini`. |
| `SIBYL_MEMORY_DB_PATH` | No | Override DB path. Default is Sibyl’s documented `~/.sibyl-memory/memory.db`. |

Do not invent Sibyl API keys. Do not commit `.env`.

## Demo (under 2 minutes)

Customer field: `acme`

1. **What is Recall?** Persistent-memory sales agent. Chat is ephemeral; Sibyl is not.
2. Chip **Demo: Session A** (or type the same line) → **Send**.
   `We were billed twice last month and opened a dispute. We only use Slack, never email.`
3. Point at **Account** (returning, recovery stage), **Memory used** (open dispute, Slack preference, “Just stored in Sibyl”), and **Recommendation** (recovery Starter, not Growth).
4. Click **New session**. Banner shows **NEW SESSION** — chat cleared, memory retained. Memory used still shows Sibyl facts as **Retrieved from Sibyl**.
5. Chip **Ask for a plan** → **Send**: `What plan should we buy?`
6. Same recovery SKU. Why-list cites dispute and Slack. That is the decision change.

Control: customer `globex`, same plan question → `growth-499`, no dispute/Slack.

## Testing

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -m pytest -v
```

The core regression is Session A persist → New session → Session B retrieve → SKU changes from Growth to recovery Starter.

## Catalog

| SKU | When |
| --- | --- |
| `growth-499` | No open dispute in Sibyl |
| `recovery-starter-199` | Open billing dispute in Sibyl |

Slack preference does not change the SKU; it changes onboarding (Slack-first, not email).
