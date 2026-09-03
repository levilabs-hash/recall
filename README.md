# Recall

Persistent-memory sales intelligence for the **Sibyl Labs Hackathon**.

## The Problem

Chat history is session-scoped. It is not an account record. When a thread ends, ordinary agents forget billing disputes, channel preferences, and deal stage. Sales teams cannot run real accounts that way: a commercial decision must survive the next conversation.

## The Solution

Recall is a browser demo backed by FastAPI and a `SalesAgent` that treats **Sibyl Memory** as the system of record for customer facts. Chat lives in the browser only. Structured entities (dispute, preference, profile), deal state, and journal events live in Sibyl (`MemoryClient.local`). A new session clears the transcript; the same customer identity still retrieves persistent memory. Offer SKUs are chosen in Python from that memory — not invented by the LLM.

## The Core Innovation

**Judge-friendly flow:** Sibyl Memory → retrieved customer state → `choose_offer` → recommendation changes

**PERSIST → RECALL → REASON → DECIDE → UPDATE → REUSE**

| Stage | What happens |
| --- | --- |
| **PERSIST** | `CustomerMemory.persist_turn` in `app/memory.py` writes entities and events through Sibyl (`set_entity`, `set_state`, `write_event`). |
| **RECALL** | `CustomerMemory.retrieve` in `app/memory.py` loads them (`get_entity`, `get_state`, `read_events`, `search_entities`) for that customer tenant. |
| **REASON** | The agent surfaces memory items, account context, and a `decision_trace` from Sibyl-backed facts (`app/present.py`). |
| **DECIDE** | `choose_offer` in `app/catalog.py`: open dispute → `recovery-starter-199`; resolved (or absent) → `growth-499`. |
| **UPDATE** | Resolving a dispute (or changing preference) is written back to Sibyl and changes deal stage. |
| **REUSE** | `POST /session/reset` clears chat only; Sibyl is untouched. Fresh sessions reuse persistent state — the recommendation path can change because memory changed. |

Memory is **load-bearing**: if Sibyl has no open dispute, Growth is the default; if an open billing dispute is on file, recovery is forced in code. Slack preference shapes onboarding copy, not the SKU. Optional OpenAI may word the reply; it cannot pick a different SKU.

## Where Sibyl memory is written and retrieved

All persistence goes through `CustomerMemory` in `app/memory.py` (official `sibyl-memory-client` only):

| Direction | Code path | SDK calls |
| --- | --- | --- |
| **Write** | `SalesAgent.handle` / `handle_events` (`app/agent.py`) → `CustomerMemory.persist_turn` | `set_tenant`, `set_entity` (`customer`/`profile`, optional `dispute`/`open`, `preference`/`primary`), `set_state` (`deal`), `write_event` |
| **Retrieve** | Every turn and account snapshot → `CustomerMemory.retrieve` (also `_safe_get` / getters) | `set_tenant`, `get_tenant`, `get_entity`, `get_state`, `read_events`, `search_entities` |

Client: `MemoryClient.local` — default `~/.sibyl-memory/memory.db`, or `SIBYL_MEMORY_DB_PATH`. Chat transcripts are not stored in Sibyl.

Offer policy: `choose_offer(has_dispute=..., preference=...)` in `app/catalog.py`. Open dispute (`status == open`) → `recovery-starter-199`; otherwise → `growth-499`. Preference only adjusts pitch/onboarding.

## Demo (under 2 minutes)

Customer field: `acme`. Goal: show that **memory changes the decision**.

1. **Session A — open billing dispute + Slack preference.** Chip **Demo: Session A** (or type):  
   `We were billed twice last month and opened a dispute. We only use Slack, never email.`
2. **Persist via Sibyl.** The turn writes dispute (`status: open`), preference (`channel: slack`), customer profile, deal state (`stage: recovery`), and a journal event.
3. **New session.** Click **New session** (`POST /session/reset`) — chat cleared only; Sibyl untouched; customer id kept.
4. **Persistent memory remains.** Account / Memory panels still show Sibyl facts (open dispute, Slack preference) as retrieved, not inventing from chat.
5. **Ask for a plan.** Chip **Ask for a plan** (or: `What plan should we buy?`) → SKU `recovery-starter-199`. `decision_trace` cites the open dispute; Slack adjusts onboarding. Memory changed the decision.
6. **Resolve → persist.** Send: `The dispute is resolved.` Sibyl updates dispute to `status: resolved`; deal stage returns toward Growth.
7. **New session again** → ask for a plan → SKU `growth-499`. Same customer, different decision, because persistent state changed.

Control: customer `globex`, same plan question with no dispute on file → `growth-499`.

## Why Sibyl Memory Is Load-Bearing

- Chat is ephemeral; customer facts are not.
- Offer selection reads Sibyl-backed dispute status in code (`choose_offer`). An open dispute forces `recovery-starter-199`; resolved or absent dispute allows `growth-499`.
- Preference entities adjust pitch/onboarding (Slack vs email) without changing SKU.
- `decision_trace` exposes recommendation, memory used, reason, and next action from those facts.
- Without Sibyl retrieve/persist, the demo’s recovery path and post-resolution switch do not work.

## Architecture

**Stack:** browser UI → FastAPI → `SalesAgent` → Sibyl `MemoryClient` (only persistence). Optional OpenAI for wording. Offer SKU chosen in `app/catalog.py`.

```mermaid
flowchart LR
  UI[Browser UI] --> API[FastAPI]
  API --> Agent[SalesAgent]
  Agent --> Sibyl[Sibyl MemoryClient]
  Agent -.->|optional wording| LLM[OpenAI]
  Agent --> Policy[choose_offer in code]
```

- No app database, Redis, or localStorage for customer facts.
- Local Sibyl SQLite via `sibyl-memory-client`.

## Running Locally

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

### Environment

From [`.env.example`](.env.example):

| Variable | Required | Purpose |
| --- | --- | --- |
| `OPENAI_API_KEY` | No | Natural-language replies. Offer SKU is chosen without a key. |
| `OPENAI_MODEL` | No | Defaults to `gpt-4o-mini`. |
| `SIBYL_MEMORY_DB_PATH` | No | Override DB path. Default is Sibyl’s documented `~/.sibyl-memory/memory.db`. |

## Testing

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -m pytest tests -v
```

What the suite covers (and does not invent):

- Session A persist → `/session/reset` → retrieve → `recovery-starter-199` (`test_fresh_session_uses_sibyl_dispute_and_preference`)
- Resolve dispute → Growth; fresh session keeps resolved state → `growth-499` (`test_resolved_dispute_drives_growth`, `test_fresh_session_retains_resolved_state`)
- Empty Sibyl DB / no prior memory → default Growth (`test_without_memory_default_offer`)
- **Load-bearing wipe:** `tests/test_load_bearing.py` :: `test_deleting_sibyl_db_drops_recovery_path` — deletes the real Sibyl DB; recovery disappears → Growth
- Preference evolution, `decision_trace` fields, streaming stages, retrieve-error fallback

Last local run: **17 passed**, 0 failed.

## Security

- Keep secrets in `.env` (never commit it). `.gitignore` excludes `.env`.
- Do not invent Sibyl API keys for this local SQLite path.
- Treat `OPENAI_API_KEY` as a secret if set.

## Attribution / prior work

Built for the Sibyl Labs Hackathon. Uses the official `sibyl-memory-client` SDK for local persistence. Original team project for this submission (not prior Sibyl Labs staff work). Demo only — not a production CRM.

## Future Direction

Labeled as future work — not implemented today:

- CRM / ticketing sync for disputes and opportunities
- Richer multi-entity account intelligence and longer-horizon deal memory
- Hardened multi-tenant auth and production deployment
