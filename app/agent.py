"""Retrieve Sibyl memory, pick an offer in code, then word the reply."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from app.catalog import CATALOG_TEXT, Offer, choose_offer
from app.memory import CustomerMemory
from app.present import account_context, decision_trace, explanations, memory_items

_log = logging.getLogger(__name__)

DISPUTE_PATTERNS = (
    r"\bdispute\b",
    r"\bbilled twice\b",
    r"\bdouble.?billed\b",
    r"\bovercharg",
    r"\brefund\b",
    r"\bchargeback\b",
    r"\bbilling (error|issue|problem)\b",
)

# Resolution phrases checked before open-dispute extraction so they do not re-open.
RESOLVE_DISPUTE_PATTERNS = (
    r"\bdispute\s+is\s+resolved\b",
    r"\bdispute\s+resolved\b",
    r"\bbilling\s+(?:issue|error|problem)\s+is\s+resolved\b",
    r"\bbilling\s+dispute\s+(?:is\s+)?resolved\b",
)

SLACK_PATTERNS = (
    r"\bslack\b",
    r"\bnever email\b",
    r"\bno email\b",
)

# Affirmative email preference. Checked after Slack so "never email" stays Slack.
EMAIL_PATTERNS = (
    r"\bemail only\b",
    r"\bonly (use |via )?email\b",
    r"\bprefer(?:s|red)? email\b",
    r"\bemail.?first\b",
    r"\bswitch(?:ing)? to email\b",
    r"\buse email(?: instead)?\b",
    r"\bemail instead\b",
)


def is_dispute_resolution(message: str) -> bool:
    text = message.lower()
    return any(re.search(p, text) for p in RESOLVE_DISPUTE_PATTERNS)


def is_open_dispute(dispute: dict[str, Any] | None) -> bool:
    """Only status=='open' counts as unresolved (drives recovery offer)."""
    if not isinstance(dispute, dict):
        return False
    return dispute.get("status", "open") == "open"


def is_resolved_dispute(dispute: dict[str, Any] | None) -> bool:
    return isinstance(dispute, dict) and dispute.get("status") == "resolved"


def extract_dispute(customer_id: str, message: str) -> dict[str, Any] | None:
    text = message.lower()
    if is_dispute_resolution(message):
        return None
    if not any(re.search(p, text) for p in DISPUTE_PATTERNS):
        return None
    return {
        "customer_id": customer_id,
        "status": "open",
        "summary": message.strip()[:500],
        "kind": "billing",
    }


def mark_dispute_resolved(
    prior: dict[str, Any] | None, customer_id: str, message: str
) -> dict[str, Any] | None:
    """Update existing dispute body to status=resolved; no-op if none on file."""
    if not isinstance(prior, dict):
        return None
    return {
        **prior,
        "customer_id": prior.get("customer_id") or customer_id,
        "status": "resolved",
        "summary": message.strip()[:500] or prior.get("summary"),
        "kind": prior.get("kind") or "billing",
    }


def extract_preference(customer_id: str, message: str) -> dict[str, Any] | None:
    text = message.lower()
    if any(re.search(p, text) for p in SLACK_PATTERNS):
        return {
            "customer_id": customer_id,
            "channel": "slack",
            "summary": "Team works in Slack only; do not lead with email.",
        }
    if any(re.search(p, text) for p in EMAIL_PATTERNS):
        return {
            "customer_id": customer_id,
            "channel": "email",
            "summary": "Team prefers email; do not lead with Slack.",
        }
    return None


def format_memory_used(retrieved: dict[str, Any], offer: Offer) -> str:
    lines: list[str] = [f"Selected SKU (code): {offer.sku} — {offer.name}"]
    dispute = retrieved.get("dispute")
    lines.append(f"Dispute entity: {dispute if dispute else 'none'}")
    preference = retrieved.get("preference")
    lines.append(f"Preference entity: {preference if preference else 'none'}")
    profile = retrieved.get("profile")
    if profile:
        lines.append(f"Profile entity: {profile}")
    events = retrieved.get("events") or []
    if events:
        lines.append(f"Journal events retrieved: {len(events)}")
    search = retrieved.get("search") or []
    if search:
        lines.append(f"FTS hits: {len(search)}")
    return "\n".join(lines)


def _memory_note(
    has_dispute: bool,
    preference: dict[str, Any] | None,
    *,
    dispute_resolved: bool = False,
) -> str:
    parts: list[str] = []
    if has_dispute:
        parts.append("Sibyl recalled an open billing dispute.")
    elif dispute_resolved:
        parts.append("Sibyl recalled a billing dispute marked resolved.")
    else:
        parts.append("No dispute on file.")
    channel = (preference or {}).get("channel")
    if channel == "slack":
        parts.append("Sibyl recalled a Slack-only communication preference.")
    elif channel == "email":
        parts.append("Sibyl recalled an email-first communication preference.")
    return " ".join(parts)


def _llm_reply(
    user_message: str,
    offer: Offer,
    has_dispute: bool,
    preference: dict[str, Any] | None,
    *,
    dispute_resolved: bool = False,
) -> str | None:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    from openai import OpenAI

    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    constraint = (
        f"You MUST recommend exactly this offer: {offer.name} ({offer.sku}, {offer.price}). "
        f"{offer.pitch} Do not recommend a different SKU. "
        "If a channel preference was recalled, say so explicitly."
    )
    try:
        client = OpenAI(api_key=api_key)
        completion = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are Recall, a B2B sales agent. "
                        + constraint
                        + " Catalog:\n"
                        + CATALOG_TEXT
                        + "\n"
                        + _memory_note(
                            has_dispute, preference, dispute_resolved=dispute_resolved
                        )
                    ),
                },
                {"role": "user", "content": user_message},
            ],
            temperature=0.3,
        )
        return (completion.choices[0].message.content or "").strip()
    except Exception:
        _log.exception("LLM request failed")
        return None


def fallback_reply(
    offer: Offer,
    has_dispute: bool,
    preference: dict[str, Any] | None,
    *,
    dispute_resolved: bool = False,
) -> str:
    bits: list[str] = []
    if has_dispute or preference or dispute_resolved:
        bits.append("I pulled your account history from persistent memory.")
    if has_dispute:
        bits.append(
            "There is an open billing dispute, so I am not pitching Growth."
        )
    elif dispute_resolved:
        bits.append(
            "The billing dispute is resolved, so Growth is available again."
        )
    channel = (preference or {}).get("channel")
    if channel == "slack":
        bits.append(
            "You told us the team lives in Slack, so onboarding stays in Slack, not email."
        )
    elif channel == "email":
        bits.append(
            "You told us the team prefers email, so onboarding stays in email, not Slack."
        )
    if not has_dispute and not preference and not dispute_resolved:
        bits.append("Based on the catalog (no customer history on file),")
    bits.append(f"Recommended: {offer.name} at {offer.price}. {offer.pitch}")
    return " ".join(bits)


class SalesAgent:
    def __init__(self, memory: CustomerMemory | None = None) -> None:
        self.memory = memory or CustomerMemory()

    def snapshot(self, customer_id: str) -> dict[str, Any]:
        retrieved = self.memory.retrieve(customer_id, customer_id)
        returning = bool(
            retrieved.get("dispute")
            or retrieved.get("preference")
            or retrieved.get("profile")
        )
        open_dispute = is_open_dispute(
            retrieved.get("dispute")
            if isinstance(retrieved.get("dispute"), dict)
            else None
        )
        offer = choose_offer(
            has_dispute=open_dispute,
            preference=retrieved.get("preference")
            if isinstance(retrieved.get("preference"), dict)
            else None,
        )
        return {
            "customer_id": customer_id,
            "returning_customer": returning,
            "memory_error": retrieved.get("error"),
            "memory_items": memory_items(retrieved, offer if returning else None),
            "account": account_context(customer_id, retrieved),
            "has_dispute": open_dispute,
            "has_preference": retrieved.get("preference") is not None,
        }

    def handle_events(self, customer_id: str, message: str):
        """Yield real pipeline stages, then the same payload as handle()."""
        yield {"stage": "retrieving", "label": "Retrieving customer memory…"}
        retrieved = self.memory.retrieve(customer_id, message)
        yield {"stage": "evaluating", "label": "Analyzing relevant context…"}
        returning = bool(
            retrieved.get("dispute")
            or retrieved.get("preference")
            or retrieved.get("profile")
        )
        prior_dispute = (
            retrieved.get("dispute")
            if isinstance(retrieved.get("dispute"), dict)
            else None
        )
        resolving = is_dispute_resolution(message)
        incoming_dispute = extract_dispute(customer_id, message)
        incoming_pref = extract_preference(customer_id, message)
        prior_pref = (
            retrieved.get("preference")
            if isinstance(retrieved.get("preference"), dict)
            else None
        )
        previous_channel = prior_pref.get("channel") if prior_pref else None
        preference_changed = bool(
            incoming_pref
            and previous_channel
            and incoming_pref.get("channel") != previous_channel
        )
        dispute_just_resolved = False
        if resolving:
            dispute = mark_dispute_resolved(prior_dispute, customer_id, message)
            dispute_just_resolved = dispute is not None
        else:
            dispute = incoming_dispute or prior_dispute
        preference = incoming_pref or retrieved.get("preference")
        has_dispute = is_open_dispute(dispute if isinstance(dispute, dict) else None)
        dispute_resolved = is_resolved_dispute(
            dispute if isinstance(dispute, dict) else None
        )
        pref = preference if isinstance(preference, dict) else None
        offer = choose_offer(has_dispute=has_dispute, preference=pref)
        yield {"stage": "preparing", "label": "Preparing recommendation…"}
        reply = _llm_reply(
            message, offer, has_dispute, pref, dispute_resolved=dispute_resolved
        ) or fallback_reply(
            offer, has_dispute, pref, dispute_resolved=dispute_resolved
        )
        persist_error = None
        try:
            self.memory.persist_turn(
                customer_id,
                message,
                reply,
                dispute=dispute if isinstance(dispute, dict) else None,
                preference=pref,
                offer_sku=offer.sku,
            )
        except Exception:
            _log.exception("Sibyl persist failed")
            persist_error = "Could not save to persistent memory."

        merged = {**retrieved, "dispute": dispute, "preference": pref}
        from_this_turn = bool(incoming_dispute or incoming_pref or dispute_just_resolved)
        # After persist, re-read deal/profile so account panel matches Sibyl.
        refreshed = self.memory.retrieve(customer_id, message)
        account_src = {
            **refreshed,
            "dispute": dispute,
            "preference": pref,
        }
        account = account_context(customer_id, account_src)
        expl = explanations(
            has_dispute=has_dispute,
            preference=pref,
            returning=returning,
            preference_changed=preference_changed,
            previous_channel=previous_channel if isinstance(previous_channel, str) else None,
            dispute_resolved=dispute_resolved,
            dispute_just_resolved=dispute_just_resolved,
        )
        trace = decision_trace(
            offer=offer,
            has_dispute=has_dispute,
            preference=pref,
            next_action=str(account.get("next_action") or ""),
            preference_changed=preference_changed,
            previous_channel=previous_channel if isinstance(previous_channel, str) else None,
            dispute_resolved=dispute_resolved,
            dispute_just_resolved=dispute_just_resolved,
        )
        yield {
            "stage": "done",
            "result": {
                "reply": reply,
                "offer_sku": offer.sku,
                "offer_name": offer.name,
                "offer_price": offer.price,
                "why": " ".join(expl),
                "explanations": expl,
                "decision_trace": trace,
                "memory_used": format_memory_used(merged, offer),
                "memory_items": memory_items(
                    merged, offer, from_this_turn=from_this_turn
                ),
                "account": account,
                "has_dispute": has_dispute,
                "has_preference": pref is not None,
                "returning_customer": returning
                or has_dispute
                or dispute_resolved
                or pref is not None,
                "memory_error": retrieved.get("error") or persist_error,
                "preference_changed": preference_changed,
            },
        }

    def handle(self, customer_id: str, message: str) -> dict[str, Any]:
        result: dict[str, Any] | None = None
        for event in self.handle_events(customer_id, message):
            if event.get("stage") == "done":
                result = event["result"]
        assert result is not None
        return result
