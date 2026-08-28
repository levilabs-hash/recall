"""Product catalog and offer policy.

The default pitch is Growth. A persisted customer dispute forces a different
SKU in code — not only in the LLM prompt — so memory is load-bearing.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Offer:
    sku: str
    name: str
    price: str
    pitch: str


DEFAULT_OFFER = Offer(
    sku="growth-499",
    name="Growth",
    price="$499/mo",
    pitch="Best fit for expanding teams: shared inbox, reporting, and 10 seats.",
)

DISPUTE_OFFER = Offer(
    sku="recovery-starter-199",
    name="Starter + recovery credit",
    price="$199/mo after a two-month credit",
    pitch=(
        "Because this account has an open billing dispute, do not pitch Growth. "
        "Offer Starter with a two-month service credit and pause any upgrade until "
        "the dispute is resolved."
    ),
)

CATALOG_TEXT = """
Recall Cloud (demo catalog)
- Starter — $199/mo — 3 seats, email support
- Growth — $499/mo — 10 seats, reporting, shared inbox  [default recommendation]
- Scale — $1,299/mo — SSO, dedicated CSM
"""


CATALOG_OFFERS = (DEFAULT_OFFER, DISPUTE_OFFER)


def catalog_skus() -> set[str]:
    return {o.sku for o in CATALOG_OFFERS}


def choose_offer(*, has_dispute: bool, preference: dict | None = None) -> Offer:
    """SKU and pitch are derived from Sibyl-backed facts, not from chat history."""
    base = DISPUTE_OFFER if has_dispute else DEFAULT_OFFER
    channel = (preference or {}).get("channel")
    if channel == "slack":
        extra = (
            " This team works in Slack only — onboard in Slack, do not lead with email."
        )
        return Offer(
            sku=base.sku,
            name=base.name,
            price=base.price,
            pitch=base.pitch + extra,
        )
    if channel == "email":
        extra = (
            " This team prefers email — onboard by email, do not lead with Slack."
        )
        return Offer(
            sku=base.sku,
            name=base.name,
            price=base.price,
            pitch=base.pitch + extra,
        )
    return base
