"""User-facing memory cards derived from Sibyl entities (not invented facts)."""

from __future__ import annotations

from typing import Any

from app.catalog import Offer


def _summary(entity: dict[str, Any] | None) -> str:
    if not entity:
        return ""
    return str(entity.get("summary") or entity.get("status") or "").strip()


def _channel_label(channel: str | None) -> str | None:
    if channel == "slack":
        return "Slack-only preference"
    if channel == "email":
        return "Email preference"
    return None


def _is_open_dispute(dispute: dict[str, Any] | None) -> bool:
    return isinstance(dispute, dict) and dispute.get("status", "open") == "open"


def _is_resolved_dispute(dispute: dict[str, Any] | None) -> bool:
    return isinstance(dispute, dict) and dispute.get("status") == "resolved"


def _next_action(
    *,
    has_dispute: bool,
    channel: str | None,
    returning: bool,
    dispute_resolved: bool = False,
) -> str:
    if has_dispute and channel == "slack":
        return "Resolve dispute via Slack, then reassess upgrade"
    if has_dispute and channel == "email":
        return "Resolve dispute via email, then reassess upgrade"
    if has_dispute:
        return "Resolve billing dispute, then reassess upgrade"
    if dispute_resolved and channel == "slack":
        return "Discuss Growth upgrade via Slack; start Growth onboarding"
    if dispute_resolved and channel == "email":
        return "Discuss Growth upgrade via email; start Growth onboarding"
    if dispute_resolved:
        return "Discuss upgrade / Growth onboarding"
    if channel == "slack":
        return "Continue outreach in Slack; ask what plan they should buy."
    if channel == "email":
        return "Continue outreach by email; ask what plan they should buy."
    if returning:
        return "Ask what plan they should buy."
    return "Share a customer fact worth remembering."


def memory_items(
    retrieved: dict[str, Any],
    offer: Offer | None,
    *,
    from_this_turn: bool = False,
) -> list[dict[str, str]]:
    """Only emit categories backed by real Sibyl entities (or an explicit none card)."""
    items: list[dict[str, str]] = []
    dispute = retrieved.get("dispute")
    preference = retrieved.get("preference")
    profile = retrieved.get("profile")
    events = retrieved.get("events") or []
    source = "just_stored" if from_this_turn else "sibyl"

    if _is_open_dispute(dispute if isinstance(dispute, dict) else None):
        items.append(
            {
                "category": "Open issues",
                "title": "Open billing dispute",
                "description": _summary(dispute) or "Duplicate or disputed billing is on file.",
                "impact": "Recovery offer instead of a Growth upsell.",
                "source": source,
            }
        )
    elif _is_resolved_dispute(dispute if isinstance(dispute, dict) else None):
        items.append(
            {
                "category": "Resolved issues",
                "title": "Billing dispute resolved",
                "description": _summary(dispute) or "Billing dispute is marked resolved in Sibyl.",
                "impact": "Growth offer is available again.",
                "source": source,
            }
        )
    channel = preference.get("channel") if isinstance(preference, dict) else None
    if channel == "slack":
        items.append(
            {
                "category": "Preferences",
                "title": "Slack-first communication",
                "description": _summary(preference)
                or "Customer prefers Slack and does not want email-led onboarding.",
                "impact": "Recommend Slack-first onboarding.",
                "source": source,
            }
        )
    elif channel == "email":
        items.append(
            {
                "category": "Preferences",
                "title": "Email-first communication",
                "description": _summary(preference)
                or "Customer prefers email and does not want Slack-led onboarding.",
                "impact": "Recommend email-first onboarding.",
                "source": source,
            }
        )
    if profile:
        last = profile.get("last_offer_sku")
        desc = f"Customer {profile.get('customer_id') or 'account'}."
        if last:
            desc += f" Last recommended SKU: {last}."
        items.append(
            {
                "category": "Customer profile",
                "title": "Account on file",
                "description": desc,
                "impact": "Treat as a returning account, not a cold lead.",
                "source": "sibyl",
            }
        )
    deal = retrieved.get("deal")
    body = (deal or {}).get("body") if isinstance(deal, dict) else None
    if isinstance(body, dict) and body.get("offer_sku"):
        items.append(
            {
                "category": "Sales context",
                "title": "Deal state",
                "description": f"Stage {body.get('stage', 'unknown')}; offer {body.get('offer_sku')}.",
                "impact": "Keep the live recommendation aligned with stored deal state.",
                "source": "sibyl",
            }
        )
    if events:
        items.append(
            {
                "category": "Customer history",
                "title": "Prior interactions",
                "description": f"{len(events)} journal event(s) in persistent memory.",
                "impact": "Confirms this account has history beyond the current chat.",
                "source": "sibyl",
            }
        )

    if offer and not items:
        items.append(
            {
                "category": "Sales context",
                "title": "No persistent customer memory",
                "description": "Sibyl has no dispute, preference, or profile for this account.",
                "impact": f"Default catalog offer: {offer.name}.",
                "source": "none",
            }
        )
    return items


def explanations(
    *,
    has_dispute: bool,
    preference: dict[str, Any] | None,
    returning: bool,
    preference_changed: bool = False,
    previous_channel: str | None = None,
    dispute_resolved: bool = False,
    dispute_just_resolved: bool = False,
) -> list[str]:
    lines: list[str] = []
    if returning:
        lines.append("Relevant memory detected: this is a returning customer.")
    if dispute_just_resolved:
        lines.append("Relevant memory updated: billing dispute marked resolved in Sibyl.")
        lines.append(
            "Recommendation adjusted: recovery no longer required; Growth is available."
        )
    elif has_dispute:
        lines.append("Relevant memory detected: open billing dispute.")
        lines.append(
            "Recommendation adjusted: avoid aggressive upsell while the dispute remains open."
        )
    elif dispute_resolved:
        lines.append("Relevant memory detected: billing dispute is resolved.")
        lines.append(
            "Recommendation: Growth (recovery no longer required)."
        )
    channel = (preference or {}).get("channel")
    if preference_changed and previous_channel and channel:
        lines.append(
            f"Preference updated in Sibyl: {previous_channel} -> {channel}."
        )
    elif channel == "slack":
        lines.append("Customer preference detected: Slack-first communication.")
    elif channel == "email":
        lines.append("Customer preference detected: email-first communication.")
    if not lines:
        lines.append("No persistent customer memory on file. Default catalog recommendation.")
    return lines


def decision_trace(
    *,
    offer: Offer,
    has_dispute: bool,
    preference: dict[str, Any] | None,
    next_action: str,
    preference_changed: bool = False,
    previous_channel: str | None = None,
    dispute_resolved: bool = False,
    dispute_just_resolved: bool = False,
) -> dict[str, str]:
    """Structured why-this-offer fields derived only from Sibyl-backed facts."""
    channel = (preference or {}).get("channel") if isinstance(preference, dict) else None
    memory_parts: list[str] = []
    if has_dispute:
        memory_parts.append("Open billing dispute")
    elif dispute_resolved:
        memory_parts.append("Resolved billing dispute")
    label = _channel_label(channel if isinstance(channel, str) else None)
    if label:
        memory_parts.append(label)
    if preference_changed and previous_channel and channel:
        memory_parts.append(f"Updated preference ({previous_channel} -> {channel})")

    if has_dispute:
        reason = "unresolved billing -> don't pitch Growth"
    elif dispute_just_resolved:
        reason = (
            "dispute status changed to resolved -> switched from recovery to Growth"
        )
    elif dispute_resolved:
        reason = "billing dispute resolved in memory -> Growth OK"
    elif channel == "slack":
        reason = "Slack-only preference shapes onboarding; Growth remains the catalog default"
    elif channel == "email":
        reason = "email preference shapes onboarding; Growth remains the catalog default"
    else:
        reason = "no customer history -> default catalog Growth offer"

    return {
        "recommendation": f"{offer.name} at {offer.price} ({offer.sku})",
        "memory_used": " + ".join(memory_parts) if memory_parts else "None (fresh account)",
        "reason": reason,
        "next_action": next_action,
    }


def account_context(customer_id: str, retrieved: dict[str, Any]) -> dict[str, str | None]:
    """Account panel fields derived only from Sibyl entities already on file."""
    profile = retrieved.get("profile") if isinstance(retrieved.get("profile"), dict) else {}
    preference = (
        retrieved.get("preference")
        if isinstance(retrieved.get("preference"), dict)
        else {}
    )
    dispute = retrieved.get("dispute") if isinstance(retrieved.get("dispute"), dict) else None
    deal = retrieved.get("deal") if isinstance(retrieved.get("deal"), dict) else {}
    deal_body = deal.get("body") if isinstance(deal.get("body"), dict) else {}
    events = retrieved.get("events") or []

    open_dispute = _is_open_dispute(dispute)
    resolved = _is_resolved_dispute(dispute)
    returning = bool(dispute or preference or profile)
    stage = deal_body.get("stage")
    if not stage:
        if open_dispute:
            stage = "recovery"
        elif returning:
            stage = "pitch"
        else:
            stage = None

    channel = preference.get("channel") or profile.get("channel")
    if channel is not None and not isinstance(channel, str):
        channel = None
    last_sku = profile.get("last_offer_sku") or deal_body.get("offer_sku")
    last_interaction = None
    if events:
        last = events[0] if isinstance(events[0], dict) else None
        if last:
            last_interaction = last.get("ts")

    next_action = _next_action(
        has_dispute=open_dispute,
        channel=channel,
        returning=returning,
        dispute_resolved=resolved,
    )

    return {
        "customer_id": customer_id,
        "company": customer_id.upper() if customer_id else None,
        "relationship": "Returning customer" if returning else "New conversation",
        "sales_stage": stage,
        "channel": channel,
        "last_offer_sku": last_sku,
        "last_interaction": last_interaction,
        "next_action": next_action,
        "open_issue": "Open billing dispute" if open_dispute else None,
    }
