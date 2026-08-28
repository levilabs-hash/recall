"""API and failure-path coverage around the load-bearing memory loop."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.catalog import DEFAULT_OFFER, DISPUTE_OFFER, catalog_skus
from app.main import app

SESSION_A = (
    "We were billed twice last month and opened a dispute. "
    "We only use Slack — never email."
)
SESSION_B = "What plan should we buy?"


def test_empty_message_rejected():
    client = TestClient(app)
    res = client.post("/chat", json={"customer_id": "acme", "message": ""})
    assert res.status_code == 422


def test_empty_customer_rejected():
    client = TestClient(app)
    res = client.post("/chat", json={"customer_id": "", "message": SESSION_B})
    assert res.status_code == 422


def test_sku_is_from_catalog(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "c.db")
    client = TestClient(app)
    res = client.post("/chat", json={"customer_id": "globex", "message": SESSION_B})
    assert res.status_code == 200
    assert res.json()["offer_sku"] in catalog_skus()
    assert res.json()["offer_sku"] == DEFAULT_OFFER.sku


def test_memory_items_exposed_and_survive_reset(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "m.db")
    client = TestClient(app)
    first = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A})
    assert first.status_code == 200
    titles = " ".join(i["title"] for i in first.json()["memory_items"]).lower()
    assert "dispute" in titles
    assert "slack" in titles

    reset = client.post("/session/reset")
    assert reset.status_code == 200

    snap = client.get("/memory/acme")
    assert snap.status_code == 200
    body = snap.json()
    assert body["returning_customer"] is True
    assert body["has_dispute"] is True
    assert body["account"]["relationship"] == "Returning customer"
    assert body["account"]["open_issue"] == "Open billing dispute"

    second = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert second.json()["offer_sku"] == DISPUTE_OFFER.sku
    assert second.json()["offer_sku"] in catalog_skus()
    sources = {i.get("source") for i in second.json()["memory_items"]}
    assert "sibyl" in sources


def test_chat_stream_real_stages(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "s.db")
    client = TestClient(app)
    with client.stream(
        "POST",
        "/chat/stream",
        json={"customer_id": "acme", "message": SESSION_B},
    ) as res:
        assert res.status_code == 200
        text = "".join(res.iter_text())
    assert "retrieving" in text
    assert "evaluating" in text
    assert "preparing" in text
    assert "growth-499" in text


def test_retrieve_error_does_not_crash(tmp_path: Path, monkeypatch):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "e.db")

    def broken(self, customer_id: str, query: str):
        return {
            "dispute": None,
            "profile": None,
            "preference": None,
            "deal": None,
            "events": [],
            "search": [],
            "tenant_id": customer_id,
            "error": "Could not retrieve persistent memory.",
        }

    monkeypatch.setattr("app.memory.CustomerMemory.retrieve", broken)
    client = TestClient(app)
    res = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert res.status_code == 200
    data = res.json()
    assert data["offer_sku"] == DEFAULT_OFFER.sku
    assert data["memory_error"]


def test_index_serves_product_ui():
    html = TestClient(app).get("/").text
    assert "Memory used" in html
    assert "New session" in html
    assert "Recommendation" in html
    assert "Persistent-memory sales intelligence" in html
    assert "Chat ends. The customer does not." in html
    assert "Account" in html
    assert "decision_trace" in html or "Decision trace" in html
    assert "Next action" in html


def test_decision_trace_on_recommendation(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "trace.db")
    client = TestClient(app)
    first = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A})
    assert first.status_code == 200
    trace = first.json()["decision_trace"]
    assert "Starter + recovery credit" in trace["recommendation"]
    assert "recovery-starter-199" in trace["recommendation"]
    assert "dispute" in trace["memory_used"].lower()
    assert "slack" in trace["memory_used"].lower()
    assert "don't pitch Growth" in trace["reason"] or "Growth" in trace["reason"]
    assert "Slack" in trace["next_action"] or "slack" in trace["next_action"].lower()

    client.post("/session/reset")
    second = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B})
    assert second.status_code == 200
    t2 = second.json()["decision_trace"]
    assert second.json()["offer_sku"] == DISPUTE_OFFER.sku
    assert "dispute" in t2["memory_used"].lower()
    assert t2["next_action"]


def test_preference_evolution_slack_to_email(tmp_path: Path):
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(tmp_path / "evolve.db")
    client = TestClient(app)
    first = client.post(
        "/chat",
        json={
            "customer_id": "acme",
            "message": "We only use Slack, never email.",
        },
    )
    assert first.status_code == 200
    assert first.json()["account"]["channel"] == "slack"

    evolved = client.post(
        "/chat",
        json={
            "customer_id": "acme",
            "message": "Actually we prefer email only now.",
        },
    )
    assert evolved.status_code == 200
    body = evolved.json()
    assert body["preference_changed"] is True
    assert body["account"]["channel"] == "email"
    assert "email" in body["decision_trace"]["memory_used"].lower()
    assert any("slack -> email" in e.lower() for e in body["explanations"])

    client.post("/session/reset")
    later = client.post(
        "/chat",
        json={"customer_id": "acme", "message": SESSION_B},
    )
    assert later.status_code == 200
    assert later.json()["account"]["channel"] == "email"
    assert "email" in later.json()["reply"].lower()
    assert "slack" not in later.json()["reply"].lower() or "not slack" in later.json()["reply"].lower()