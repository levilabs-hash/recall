"""Load-bearing memory: dispute + preference in Sibyl change the offer across sessions."""

from __future__ import annotations

import gc
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.catalog import DEFAULT_OFFER, DISPUTE_OFFER, choose_offer
from app.agent import (
    extract_dispute,
    extract_preference,
    is_dispute_resolution,
    is_open_dispute,
)
from app.memory import CustomerMemory
from app.main import app

SESSION_A = (
    "We were billed twice last month and opened a dispute. "
    "We only use Slack — never email."
)
SESSION_B = "What plan should we buy?"
RESOLVE = "The dispute is resolved."


def _sibyl_db_siblings(db: Path) -> list[Path]:
    """SQLite main file plus WAL/SHM sidecars if present."""
    return [db, Path(str(db) + "-wal"), Path(str(db) + "-shm")]


def _force_close_sibyl_handles(db: Path) -> None:
    """Drop MemoryClient SQLite locks before unlinking (Windows)."""
    try:
        mem = CustomerMemory(str(db))
        try:
            mem._client.storage.close()
        except Exception:
            pass
        del mem
    except Exception:
        pass
    gc.collect()


def _unlink_sibyl_db(db: Path, *, attempts: int = 10) -> None:
    """Delete the real Sibyl DB files with short retries for Windows locks."""
    _force_close_sibyl_handles(db)
    last_err: OSError | None = None
    for _ in range(attempts):
        last_err = None
        pending = [p for p in _sibyl_db_siblings(db) if p.exists()]
        if not pending:
            return
        for path in pending:
            try:
                path.unlink()
            except OSError as exc:
                last_err = exc
        gc.collect()
        time.sleep(0.05)
    pending = [p for p in _sibyl_db_siblings(db) if p.exists()]
    if pending:
        # Last resort: rename away so the old path cannot be reopened with prior state.
        for path in pending:
            tomb = path.with_name(path.name + ".deleted")
            try:
                path.replace(tomb)
            except OSError as exc:
                last_err = exc
        still = [p for p in _sibyl_db_siblings(db) if p.exists()]
        if still:
            raise AssertionError(f"Could not remove Sibyl DB files {still}: {last_err}")


def test_extractors():
    assert extract_dispute("acme", "hello") is None
    assert extract_preference("acme", "hello") is None
    d = extract_dispute("acme", SESSION_A)
    p = extract_preference("acme", SESSION_A)
    assert d is not None and d["kind"] == "billing"
    assert d["status"] == "open"
    assert p is not None and p["channel"] == "slack"
    email = extract_preference("acme", "Actually we prefer email only now.")
    assert email is not None and email["channel"] == "email"
    # "never email" must stay Slack, not flip to email
    assert extract_preference("acme", "We only use Slack, never email.")["channel"] == "slack"
    # Resolution phrases must not open a new dispute
    assert is_dispute_resolution(RESOLVE)
    assert is_dispute_resolution("dispute resolved")
    assert is_dispute_resolution("billing issue is resolved")
    assert extract_dispute("acme", RESOLVE) is None
    assert extract_dispute("acme", "Our billing issue is resolved") is None


def test_offer_policy():
    assert choose_offer(has_dispute=False).sku == DEFAULT_OFFER.sku
    assert choose_offer(has_dispute=True).sku == DISPUTE_OFFER.sku
    slack = choose_offer(has_dispute=True, preference={"channel": "slack"})
    assert slack.sku == DISPUTE_OFFER.sku
    assert "Slack" in slack.pitch
    email = choose_offer(has_dispute=False, preference={"channel": "email"})
    assert email.sku == DEFAULT_OFFER.sku
    assert "email" in email.pitch.lower()
    # Resolved body must not count as open
    assert is_open_dispute({"status": "open", "kind": "billing"})
    assert not is_open_dispute({"status": "resolved", "kind": "billing"})
    assert not is_open_dispute(None)


def test_unresolved_dispute_drives_recovery(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "open.db")
    client = TestClient(app)
    res = client.post(
        "/chat",
        json={"customer_id": "acme", "message": "We were billed twice and opened a dispute."},
    )
    assert res.status_code == 200
    assert res.json()["offer_sku"] == DISPUTE_OFFER.sku
    assert res.json()["has_dispute"] is True


def test_resolved_dispute_drives_growth(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "resolve.db")
    client = TestClient(app)
    first = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A})
    assert first.status_code == 200
    assert first.json()["offer_sku"] == DISPUTE_OFFER.sku

    resolved = client.post("/chat", json={"customer_id": "acme", "message": RESOLVE})
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["offer_sku"] == DEFAULT_OFFER.sku
    assert body["has_dispute"] is False
    trace = body["decision_trace"]
    assert "resolved" in trace["memory_used"].lower()
    assert "Growth" in trace["reason"] or "growth" in trace["reason"].lower()
    assert "Growth" in trace["next_action"] or "upgrade" in trace["next_action"].lower()

    stored = CustomerMemory(str(tmp_path / "resolve.db"))
    d = stored.get_dispute("acme")
    assert d is not None
    assert d.get("status") == "resolved"


def test_fresh_session_retains_resolved_state(tmp_path: Path):
    """Persist resolve, reset chat, ask plan → growth-499 (not recovery)."""
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "fresh-resolve.db")
    client = TestClient(app)

    assert (
        client.post("/chat", json={"customer_id": "acme", "message": SESSION_A}).json()[
            "offer_sku"
        ]
        == DISPUTE_OFFER.sku
    )
    assert (
        client.post("/chat", json={"customer_id": "acme", "message": RESOLVE}).json()[
            "offer_sku"
        ]
        == DEFAULT_OFFER.sku
    )

    reset = client.post("/session/reset")
    assert reset.status_code == 200

    second = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert second.status_code == 200
    body = second.json()
    assert body["offer_sku"] == DEFAULT_OFFER.sku
    assert body["offer_sku"] == "growth-499"
    assert body["has_dispute"] is False
    t = body["decision_trace"]
    assert "resolved" in t["memory_used"].lower()
    assert "Growth" in t["reason"] or "growth" in t["reason"].lower()
    assert t["next_action"]
    assert "slack" in body["reply"].lower()


def test_fresh_session_uses_sibyl_dispute_and_preference(tmp_path: Path):
    db = tmp_path / "memory.db"
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(db)
    client = TestClient(app)

    first = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A})
    assert first.status_code == 200
    assert first.json()["offer_sku"] == DISPUTE_OFFER.sku

    stored = CustomerMemory(str(db))
    assert stored.get_dispute("acme") is not None
    assert stored.get_dispute("acme").get("status") == "open"
    pref = stored.get_preference("acme")
    assert pref is not None
    assert pref.get("channel") == "slack"
    events = stored.retrieve("acme", "plan")["events"]
    assert len(events) >= 1

    reset = client.post("/session/reset")
    assert reset.status_code == 200

    second = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert second.status_code == 200
    body = second.json()
    assert body["offer_sku"] == DISPUTE_OFFER.sku
    used = body["memory_used"].lower()
    assert "billing" in used
    assert "preference entity" in used
    assert "slack" in used
    reply = body["reply"].lower()
    assert "slack" in reply
    assert "not pitching growth" in reply


def test_without_memory_default_offer(tmp_path: Path):
    db = tmp_path / "empty.db"
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(db)
    client = TestClient(app)
    res = client.post(
        "/chat",
        json={"customer_id": "acme", "message": SESSION_B},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["offer_sku"] == DEFAULT_OFFER.sku
    assert "slack" not in data["reply"].lower()
    assert "dispute" not in data["reply"].lower() or "no customer history" in data["reply"].lower()
    assert data["has_dispute"] is False
    assert data["has_preference"] is False


def test_deleting_sibyl_db_drops_recovery_path(tmp_path: Path):
    """Persist → cross-session recovery → delete real Sibyl DB → Growth again."""
    db = tmp_path / "memory.db"
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(db)
    client = TestClient(app)

    # Session A: dispute + Slack → recovery, and facts land in Sibyl.
    first = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A})
    assert first.status_code == 200
    assert first.json()["offer_sku"] == "recovery-starter-199"

    stored = CustomerMemory(str(db))
    dispute = stored.get_dispute("acme")
    pref = stored.get_preference("acme")
    assert dispute is not None and dispute.get("status") == "open"
    assert pref is not None and pref.get("channel") == "slack"
    try:
        stored._client.storage.close()
    except Exception:
        pass
    del stored
    gc.collect()

    reset = client.post("/session/reset")
    assert reset.status_code == 200

    # Session B: empty chat, same customer — recovery only if Sibyl still has the dispute.
    second = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert second.status_code == 200
    body = second.json()
    assert body["offer_sku"] == "recovery-starter-199"
    assert body["has_dispute"] is True
    used = body["memory_used"].lower()
    assert "billing" in used
    assert "preference entity" in used
    assert "slack" in used
    assert any(
        item.get("source") == "sibyl" for item in body.get("memory_items") or []
    )

    # Delete the actual persistent Sibyl files used by this test (not a monkeypatch).
    _unlink_sibyl_db(db)
    assert not db.exists()
    assert not Path(str(db) + "-wal").exists()
    assert not Path(str(db) + "-shm").exists()

    # Point at a brand-new empty path so Session B after wipe cannot reopen old state,
    # even if a renamed tombstone still exists on disk.
    empty = tmp_path / "after-delete.db"
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(empty)
    client = TestClient(app)

    reset2 = client.post("/session/reset")
    assert reset2.status_code == 200

    third = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert third.status_code == 200
    after = third.json()
    assert after["offer_sku"] == "growth-499"
    assert after["has_dispute"] is False
    assert after["has_preference"] is False
