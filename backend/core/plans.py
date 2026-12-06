"""Commercial subscription plans (prices, display copy) served by the API.

Web and mobile render their pricing pages from ``GET /payments/plans`` — no
plan data is hardcoded in the clients. Entitlements (credits, daily quotas)
come from ``core.catalog`` so admin overrides show through; only commercial
fields (price, label, marketing copy) live here.

Prices are sized for a >=30% margin after ~3% mobile-money aggregator fees at
full credit burn (see ``core.pricing`` for the credit/cost math).
"""

from __future__ import annotations

from typing import Any, Optional

from backend.core import catalog
from backend.core.config import Settings

#: Billing period covered by one subscription purchase.
PERIOD_DAYS = 30

#: XOF price per period by tier.
PRICE_XOF: dict[str, int] = {"gratuit": 0, "pro": 5000, "cabinet": 15000}

#: Tiers allowed to use chat attachments (documents, images, audio uploads).
ATTACHMENT_TIERS: tuple[str, ...] = ("pro", "cabinet")


def attachments_allowed(tier: str) -> bool:
    """True when the subscription tier may upload chat attachments."""
    return (tier or "").strip().lower() in ATTACHMENT_TIERS

_COMMERCIAL: dict[str, dict[str, Any]] = {
    "gratuit": {
        "label": "Gratuit",
        "tagline": "Pour découvrir la recherche juridique augmentée.",
        "purchasable": False,
        "highlight": False,
        "perks": [
            "Recherche dans tout le corpus juridique",
            "Chat juridique avec citations",
            "Analyse de documents personnels",
        ],
    },
    "pro": {
        "label": "Pro",
        "tagline": "Pour les juristes et professionnels au quotidien.",
        "purchasable": True,
        "highlight": True,
        "perks": [
            "Rédaction d'actes et de contrats",
            "Analyse complète de dossiers",
            "Export Word, PDF et Markdown",
            "Support prioritaire",
        ],
    },
    "cabinet": {
        "label": "Cabinet",
        "tagline": "La puissance maximale pour les cabinets d'avocats.",
        "purchasable": True,
        "highlight": False,
        "perks": [
            "Volume maximal de crédits IA (1 500 / mois)",
            "Rédaction d'actes et de contrats",
            "Analyse complète de dossiers",
            "Export Word, PDF et Markdown",
            "Support prioritaire dédié",
        ],
    },
}


def get_plan(tier: str, *, settings: Optional[Settings] = None) -> dict[str, Any]:
    """One plan = commercial copy + live entitlements from the catalog."""
    key = tier if tier in catalog.TIER_ORDER else catalog.DEFAULT_TIER
    commercial = _COMMERCIAL[key]
    entitlements = catalog.get_tier(key, settings=settings)
    return {
        "tier": key,
        "label": commercial["label"],
        "tagline": commercial["tagline"],
        "price_xof": PRICE_XOF[key],
        "currency": "XOF",
        "period_days": PERIOD_DAYS,
        "purchasable": commercial["purchasable"],
        "highlight": commercial["highlight"],
        "monthly_credits": entitlements.get("monthly_credits", 0),
        "perks": list(commercial["perks"]),
    }


def list_plans(*, settings: Optional[Settings] = None) -> list[dict[str, Any]]:
    """All plans in display order (gratuit, pro, cabinet)."""
    return [get_plan(tier, settings=settings) for tier in catalog.TIER_ORDER]


def purchasable_plan(tier: str, *, settings: Optional[Settings] = None) -> Optional[dict[str, Any]]:
    """The plan for one checkout, or None when the tier is not sellable."""
    plan = get_plan((tier or "").strip().lower(), settings=settings)
    if not plan["purchasable"] or plan["price_xof"] <= 0:
        return None
    return plan
