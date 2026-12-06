"""Failed-login lockout: per-identifier failure counter with a timed lock.

Brute-force backstop on top of the per-IP rate limit (the middleware): an
attacker rotating IPs still hits this per-account wall. Counters live in the
shared cache so the lock holds across uvicorn workers; when the cache is
unavailable every check degrades to "not locked" (fail-open) — login
availability then beats lockout strictness, and the per-IP limiter still
applies. All messages seen by clients stay generic so the lock state never
reveals whether an account exists.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from backend.core.cache import CacheProtocol
from backend.core.config import Settings

logger = logging.getLogger(__name__)

_FAIL_PREFIX = "auth_fail:"
_LOCK_PREFIX = "auth_lock:"


async def is_locked(identifier: str, cache: Optional[CacheProtocol]) -> bool:
    """True while ``identifier`` has an active lock entry."""
    if cache is None:
        return False
    try:
        return await cache.get(f"{_LOCK_PREFIX}{identifier}") is not None
    except Exception:
        return False


async def record_failure(identifier: str, cache: Optional[CacheProtocol], settings: Settings) -> None:
    """Count one failed attempt; lock the identifier at the threshold."""
    if cache is None:
        return
    ttl = settings.auth_lockout_minutes * 60
    key = f"{_FAIL_PREFIX}{identifier}"
    try:
        entry = await cache.get(key)
        count = int(entry.get("count", 0)) + 1 if isinstance(entry, dict) else 1
        if count >= settings.auth_lockout_threshold:
            await cache.set(
                f"{_LOCK_PREFIX}{identifier}",
                {"until": int(time.time()) + ttl},
                ttl=ttl,
            )
            await cache.delete(key)
            logger.warning(
                "login lockout triggered", extra={"identifier": identifier, "minutes": settings.auth_lockout_minutes}
            )
        else:
            await cache.set(key, {"count": count}, ttl=ttl)
    except Exception:
        pass  # lockout bookkeeping must never break the login path


async def clear_failures(identifier: str, cache: Optional[CacheProtocol]) -> None:
    """Reset the counter after a successful login (locks expire on their own)."""
    if cache is None:
        return
    try:
        await cache.delete(f"{_FAIL_PREFIX}{identifier}")
    except Exception:
        pass
