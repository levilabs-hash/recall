"""One-shot persist → fresh session → recall check (no invented Sibyl APIs)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.pop("OPENAI_API_KEY", None)

from fastapi.testclient import TestClient

from app.catalog import DEFAULT_OFFER, DISPUTE_OFFER
from app.main import app
from app.memory import CustomerMemory

SESSION_A = (
    "We were billed twice last month and opened a dispute. "
    "We only use Slack — never email."
)
SESSION_B = "What plan should we buy?"


def main() -> None:
    db = Path(tempfile.mkdtemp()) / "demo.db"
    os.environ["SIBYL_MEMORY_DB_PATH"] = str(db)
    client = TestClient(app)

    r1 = client.post("/chat", json={"customer_id": "acme", "message": SESSION_A}).json()
    mem = CustomerMemory(str(db))
    print("SESSION_A sku", r1["offer_sku"])
    print("sibyl dispute", mem.get_dispute("acme"))
    print("sibyl preference", mem.get_preference("acme"))
    print("sibyl events", len(mem.retrieve("acme", "plan")["events"]))

    client.post("/session/reset")
    r2 = client.post("/chat", json={"customer_id": "acme", "message": SESSION_B}).json()
    print("SESSION_B sku", r2["offer_sku"], "generic", DEFAULT_OFFER.sku)
    print("SESSION_B slack", "slack" in r2["reply"].lower())
    print("SESSION_B memory_used\n", r2["memory_used"])

    r3 = client.post(
        "/chat", json={"customer_id": "globex", "message": SESSION_B}
    ).json()
    print("CONTROL globex sku", r3["offer_sku"])
    print("CONTROL slack", "slack" in r3["reply"].lower())
    print("DIFFERS", r2["offer_sku"] == DISPUTE_OFFER.sku and r3["offer_sku"] == DEFAULT_OFFER.sku)


if __name__ == "__main__":
    main()
