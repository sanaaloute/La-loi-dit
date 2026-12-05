"""Payments router: plans, checkout intents, provider webhook, status.

All subscription logic lives server-side (here, ``core.plans`` and
``payments.yengapay``): web and mobile clients only render the plan catalog
and open the hosted checkout URL returned by ``POST /payments/intent``.

Flow: the client creates an intent and redirects the user to the Yengapay
checkout page; Yengapay notifies ``POST /payments/webhook`` (HMAC-verified)
which grants the purchased tier; clients poll ``GET /payments/{id}/status``
to learn the outcome (the status endpoint also reconciles a missed webhook
by polling the provider best-effort).
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.api.deps import get_ctx, require_user
from backend.core import plans
from backend.payments.yengapay import (
    STATUS_MAP,
    YengapayClient,
    compact_json,
    extract_intent_id,
    extract_status,
    verify_webhook_signature,
)
from backend.security.jwt import TokenPayload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["payments"])


class IntentRequest(BaseModel):
    tier: str


@router.get("/plans")
async def list_plans(request: Request) -> dict[str, Any]:
    """Public plan catalog for the pricing pages (web + mobile)."""
    ctx = get_ctx(request)
    return {
        "plans": plans.list_plans(settings=ctx.settings),
        "payments_enabled": YengapayClient(ctx.settings).configured,
        "currency": "XOF",
    }


@router.post("/intent")
async def create_intent(
    payload: IntentRequest,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """Create one purchase and its Yengapay hosted-checkout URL."""
    ctx = get_ctx(request)
    client = YengapayClient(ctx.settings)
    if not client.configured:
        raise HTTPException(status_code=503, detail="payments not configured")
    plan = plans.purchasable_plan(payload.tier, settings=ctx.settings)
    if plan is None:
        raise HTTPException(status_code=400, detail="unknown or non-purchasable tier")
    if ctx.user_store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")

    reference = f"yaw-{uuid.uuid4().hex[:20]}"
    record = await ctx.user_store.create_payment(
        user.user_id,
        {"reference": reference, "tier_target": plan["tier"], "amount_xof": plan["price_xof"]},
    )
    if record is None:
        raise HTTPException(status_code=503, detail="user store unavailable")

    data = await client.create_payment_intent(
        amount_xof=plan["price_xof"],
        reference=reference,
        articles=[
            {
                "title": f"Yawoto {plan['label']} — {plan['period_days']} jours",
                "description": plan["tagline"],
                "price": float(plan["price_xof"]),
            }
        ],
    )
    if data is None:
        await ctx.user_store.transition_payment_status(reference, "failed")
        raise HTTPException(status_code=502, detail="payment provider unreachable")

    checkout_url = data["checkoutPageUrlWithPaymentToken"]
    await ctx.user_store.update_payment_checkout(
        record["id"],
        checkout_url=checkout_url,
        intent_id=extract_intent_id(data),
        raw_json=compact_json(data),
    )
    return {
        "payment_id": record["id"],
        "reference": reference,
        "tier": plan["tier"],
        "amount_xof": plan["price_xof"],
        "checkout_url": checkout_url,
    }


@router.post("/webhook")
async def webhook(request: Request) -> dict[str, Any]:
    """Yengapay payment notification (public, HMAC-SHA256 verified).

    Unknown references are acked with 200 so the provider does not retry a
    notification we can never match.
    """
    ctx = get_ctx(request)
    body = await request.body()
    signature = request.headers.get("x-webhook-hash", "")
    if not verify_webhook_signature(ctx.settings.yengapay_webhook_secret, body, signature):
        raise HTTPException(status_code=401, detail="invalid webhook signature")
    try:
        data = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid JSON payload")

    reference = str(data.get("reference") or "")
    status = STATUS_MAP.get(str(data.get("paymentStatus") or "").upper(), "")
    transaction_id = str(data.get("id") or "")
    if not reference or not status:
        raise HTTPException(status_code=400, detail="incomplete webhook payload")
    if ctx.user_store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")

    payment, transitioned = await ctx.user_store.transition_payment_status(
        reference,
        status,
        transaction_id=transaction_id,
        raw_json=compact_json(data),
    )
    if payment is None:
        return {"received": True, "matched": False}
    if transitioned and status == "paid":
        await ctx.user_store.set_tier(payment["user_id"], payment["tier_target"], days=plans.PERIOD_DAYS)
        logger.info(
            "payment %s paid; user %s upgraded to %s",
            reference,
            payment["user_id"],
            payment["tier_target"],
        )
    return {"received": True, "matched": True}


@router.get("/me")
async def my_payments(
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """The caller's purchase history, newest first."""
    ctx = get_ctx(request)
    if ctx.user_store is None:
        return {"payments": []}
    return {"payments": await ctx.user_store.list_payments(user.user_id)}


@router.get("/{payment_id}/status")
async def payment_status(
    payment_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """One purchase's status (owner-scoped), reconciled best-effort live.

    When the row is still pending and we hold a provider intent id, the
    provider is polled once: a missed webhook is then applied exactly as if
    it had arrived (including the tier grant on success).
    """
    ctx = get_ctx(request)
    if ctx.user_store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")
    payment = await ctx.user_store.get_payment_for_user(payment_id, user.user_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="payment not found")

    current_tier = user.tier
    if payment["status"] == "pending" and payment["intent_id"]:
        client = YengapayClient(ctx.settings)
        live = await client.get_payment_intent(payment["intent_id"])
        live_status = extract_status(live) if live else ""
        if live_status and live_status != "pending":
            updated, transitioned = await ctx.user_store.transition_payment_status(
                payment["reference"],
                live_status,
                transaction_id=str((live or {}).get("id") or ""),
                raw_json=compact_json(live or {}),
            )
            if updated is not None:
                payment = updated
            if transitioned and live_status == "paid":
                await ctx.user_store.set_tier(
                    payment["user_id"], payment["tier_target"], days=plans.PERIOD_DAYS
                )
                # The JWT-derived tier predates this request's grant — re-read.
                record = await ctx.user_store.get_by_id(user.user_id)
                current_tier = record.tier if record is not None else payment["tier_target"]

    return {
        "payment_id": payment["id"],
        "reference": payment["reference"],
        "status": payment["status"],
        "tier_target": payment["tier_target"],
        "amount_xof": payment["amount_xof"],
        "paid_at": payment["paid_at"],
        # Only a still-payable purchase exposes its checkout URL.
        "checkout_url": payment["checkout_url"] if payment["status"] == "pending" else "",
        "current_tier": current_tier,
    }
