"""Thin wrapper around documented sibyl-memory-client APIs only.

From the installed SDK (v0.7.0) and official concepts docs:
  MemoryClient.local(path, tenant_id=...)
  set_tenant / get_tenant
  set_entity / get_entity  (get_entity raises NotFoundError)
  write_event / read_events
  search_entities
  set_state / get_state
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import logging

from sibyl_memory_client import MemoryClient
from sibyl_memory_client.exceptions import NotFoundError, SibylMemoryError, ValidationError

_log = logging.getLogger(__name__)

_SAFE_ID = re.compile(r"[^a-zA-Z0-9._-]+")


def default_db_path() -> str:
    override = os.getenv("SIBYL_MEMORY_DB_PATH")
    if override:
        return override
    return str(Path.home() / ".sibyl-memory" / "memory.db")


def sanitize_customer_id(customer_id: str) -> str:
    cleaned = _SAFE_ID.sub("-", customer_id.strip().lower()).strip("-")
    return cleaned or "customer"


def _entity_body(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    body = row.get("body")
    return body if isinstance(body, dict) else row


class CustomerMemory:
    """Per-customer facts in Sibyl. Chat transcripts are not stored here."""

    def __init__(self, db_path: str | None = None) -> None:
        path = db_path or default_db_path()
        Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._client = MemoryClient.local(path)

    def _for_customer(self, customer_id: str) -> MemoryClient:
        tenant = sanitize_customer_id(customer_id)
        self._client.set_tenant(tenant)
        return self._client

    def get_dispute(self, customer_id: str) -> dict[str, Any] | None:
        return self._safe_get(customer_id, "dispute", "open")

    def get_profile(self, customer_id: str) -> dict[str, Any] | None:
        return self._safe_get(customer_id, "customer", "profile")

    def get_preference(self, customer_id: str) -> dict[str, Any] | None:
        return self._safe_get(customer_id, "preference", "primary")

    def retrieve(self, customer_id: str, query: str) -> dict[str, Any]:
        empty: dict[str, Any] = {
            "dispute": None,
            "profile": None,
            "preference": None,
            "deal": None,
            "events": [],
            "search": [],
            "tenant_id": sanitize_customer_id(customer_id),
            "error": None,
        }
        try:
            client = self._for_customer(customer_id)
            dispute = self._safe_get(customer_id, "dispute", "open")
            profile = self._safe_get(customer_id, "customer", "profile")
            preference = self._safe_get(customer_id, "preference", "primary")
            deal = client.get_state("deal")
            events = client.read_events(limit=20)
            search: list[Any] = []
            try:
                search = client.search_entities(
                    query[:200] or sanitize_customer_id(customer_id)
                )
            except ValidationError:
                search = []
            return {
                "dispute": dispute,
                "profile": profile,
                "preference": preference,
                "deal": deal,
                "events": events,
                "search": search,
                "tenant_id": client.get_tenant(),
                "error": None,
            }
        except SibylMemoryError:
            _log.exception("Sibyl retrieve failed for tenant")
            empty["error"] = "Could not retrieve persistent memory."
            return empty
        except OSError:
            _log.exception("Sibyl storage unavailable")
            empty["error"] = "Persistent memory storage is unavailable."
            return empty

    def persist_turn(
        self,
        customer_id: str,
        user_message: str,
        reply: str,
        *,
        dispute: dict[str, Any] | None,
        preference: dict[str, Any] | None,
        offer_sku: str,
    ) -> None:
        del user_message, reply  # not stored in journal payloads
        client = self._for_customer(customer_id)
        profile_body: dict[str, Any] = {
            "customer_id": sanitize_customer_id(customer_id),
            "last_offer_sku": offer_sku,
        }
        if preference:
            profile_body["channel"] = preference.get("channel")
        client.set_entity("customer", "profile", profile_body)
        open_dispute = (
            isinstance(dispute, dict) and dispute.get("status", "open") == "open"
        )
        client.set_state(
            "deal",
            {"stage": "recovery" if open_dispute else "pitch", "offer_sku": offer_sku},
        )
        if dispute:
            # Keep category/name "dispute"/"open" stable for get_dispute; body.status is source of truth.
            client.set_entity("dispute", "open", dispute)
        if preference:
            client.set_entity("preference", "primary", preference)
        client.write_event(
            acted=[
                f"offer={offer_sku}",
            ],
            extra={"customer_id": sanitize_customer_id(customer_id)},
        )

    def _safe_get(self, customer_id: str, category: str, name: str) -> dict[str, Any] | None:
        client = self._for_customer(customer_id)
        try:
            row = client.get_entity(category, name)
        except NotFoundError:
            return None
        except SibylMemoryError:
            _log.exception("Sibyl get_entity failed")
            return None
        return _entity_body(row)
