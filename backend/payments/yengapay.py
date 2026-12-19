"""Yengapay REST client — hosted checkout ("paiement indirect") + webhooks.

Contract (from the official WooCommerce plugin ``kreezus/wordpress-yengapay``
and the merchant documentation):

- Create intent: ``POST {base}/api/v1/groups/{group_id}/payment-intent/{project_id}``
  with header ``x-api-key`` and body ``{"paymentAmount": <float XOF>,
  "reference": str, "apiEnv": "test" | "prod",
  "articles": [{"title", "description", "price"}]}``. Sandbox and production
  use the same host; ``apiEnv`` selects the provider environment.
  The 200/201 response carries ``checkoutPageUrlWithPaymentToken`` — the user
  is redirected there to pick an operator (Orange Money, Moov, Telecel,
  Coris…) and pay.
- Webhook: Yengapay POSTs ``{"reference", "paymentStatus", "id"}`` with the
  header ``X-Webhook-Hash`` = HMAC-SHA256 hex of the raw request body keyed by
  the project webhook secret. Statuses: PENDING | DONE | FAILED | CANCELLED.

The webhook URL and the post-payment redirect URL are configured in the
Yengapay project settings (app.yengapay.com), not per request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any, Optional

import httpx

from backend.core.config import Settings

logger = logging.getLogger(__name__)

_BASE_URLS = {
    "production": "https://api.yengapay.com",
    "staging": "https://api.yengapay.com",
}

#: Yengapay payment statuses -> internal payment row statuses.
STATUS_MAP = {
    "DONE": "paid",
    "FAILED": "failed",
    "CANCELLED": "cancelled",
    "PENDING": "pending",
}


def verify_webhook_signature(secret: str, payload: bytes, header_hash: str) -> bool:
    """Constant-time HMAC-SHA256 hex check of one raw webhook body."""
    if not secret or not payload or not header_hash:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_hash.strip().lower())


def extract_intent_id(data: dict[str, Any]) -> str:
    """Best-effort intent id from a creation response (shape not documented)."""
    for key in ("paymentIntentId", "payment_intent_id", "intentId", "id"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    nested = data.get("paymentIntent")
    if isinstance(nested, dict):
        value = nested.get("id")
        if isinstance(value, str):
            return value
    return ""


def extract_status(data: dict[str, Any]) -> str:
    """Normalised internal status from any Yengapay status payload ("" = unknown)."""
    for key in ("paymentStatus", "status"):
        raw = data.get(key)
        if isinstance(raw, str) and raw.upper() in STATUS_MAP:
            return STATUS_MAP[raw.upper()]
    return ""


def compact_json(data: Any, limit: int = 4000) -> str:
    """JSON for the audit column, capped so a hostile payload stays small."""
    try:
        return json.dumps(data, ensure_ascii=False, default=str)[:limit]
    except Exception:
        return ""


class YengapayClient:
    """Minimal async client; query methods return None instead of raising."""

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        s = self.settings
        return bool(s.yengapay_api_key and s.yengapay_group_id and s.yengapay_project_id)

    @property
    def base_url(self) -> str:
        env = (self.settings.yengapay_environment or "production").strip().lower()
        return _BASE_URLS.get(env, _BASE_URLS["production"])

    @property
    def api_env(self) -> str:
        env = (self.settings.yengapay_environment or "production").strip().lower()
        return "test" if env in {"staging", "sandbox", "test"} else "prod"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.settings.yengapay_api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def create_payment_intent(
        self,
        *,
        amount_xof: float,
        reference: str,
        articles: list[dict[str, Any]],
        timeout: float = 30.0,
    ) -> Optional[dict[str, Any]]:
        """Create one hosted-checkout intent; None on any API/network failure."""
        if not self.configured:
            return None
        url = (
            f"{self.base_url}/api/v1/groups/{self.settings.yengapay_group_id}"
            f"/payment-intent/{self.settings.yengapay_project_id}"
        )
        payload = {
            "paymentAmount": float(amount_xof),
            "reference": reference,
            "apiEnv": self.api_env,
            "articles": articles,
        }
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload, headers=self._headers())
            if response.status_code not in (200, 201):
                logger.warning(
                    "yengapay intent creation failed: HTTP %s %.200s",
                    response.status_code,
                    response.text,
                )
                return None
            data = response.json()
        except Exception:
            logger.warning("yengapay intent creation error", exc_info=True)
            return None
        if not isinstance(data, dict) or not data.get("checkoutPageUrlWithPaymentToken"):
            logger.warning("yengapay intent response without checkout URL: %.200s", data)
            return None
        return data

    async def get_payment_intent(self, intent_id: str, timeout: float = 15.0) -> Optional[dict[str, Any]]:
        """Best-effort live status poll; None on any failure.

        The path shape is inferred from the direct-payment convention
        (``GET .../direct-payment/status/{id}``); confirm it against the API
        docs once real credentials are available — a miss just yields None
        and callers fall back to the webhook-updated database status.
        """
        if not self.configured or not intent_id:
            return None
        url = (
            f"{self.base_url}/api/v1/groups/{self.settings.yengapay_group_id}"
            f"/payment-intent/{self.settings.yengapay_project_id}/{intent_id}"
        )
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(url, headers=self._headers())
            if response.status_code != 200:
                return None
            data = response.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None
