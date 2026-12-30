"""UserStore: async account persistence with an offline-safe bootstrap.

Same lazy pattern as ``backend.memory.store.MemoryStore``: the engine is
created on first use, the configured database falls back to a local SQLite
file, and if no database is reachable the store degrades to "dev-user-only"
mode — every method returns None/raises nothing, the API keeps booting with
the env-var dev users, and a warning is logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel

from backend.core import catalog
from backend.core.config import Settings
from backend.core.exceptions import UserAlreadyExistsError
from backend.core.models import Role
from backend.security.passwords import hash_password, verify_password
from backend.users.models import TABLES, USER_MIGRATIONS, metadata

logger = logging.getLogger(__name__)


def normalize_phone(raw: str) -> str:
    """Canonical phone form (E.164-ish): optional leading ``+`` then 6-15 digits.

    Spaces, dashes, dots and parentheses are stripped. Returns "" when the
    input is not a plausible phone number.
    """
    cleaned = re.sub(r"[\s.\-()]", "", raw.strip())
    return cleaned if re.fullmatch(r"\+?\d{6,15}", cleaned) else ""


async def probe_database(settings: Settings, timeout: float = 3.0) -> bool:
    """Cheap ``SELECT 1`` against the CONFIGURED database_url (no fallback).

    Used by /ready: readiness reports the configured infrastructure, never
    the degraded local substitutes.
    """
    try:
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        try:
            async with asyncio.timeout(timeout):
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            return True
        finally:
            try:
                await engine.dispose()
            except Exception:
                pass
    except Exception:
        return False


def _utcnow_dt() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_iso() -> str:
    return _utcnow_dt().isoformat()


def _dossier_row(r: Any) -> dict[str, Any]:
    """Normalize a user_dossiers row into the API payload shape."""
    return {
        "id": r.id,
        "name": r.name or "",
        "original_name": r.original_name or "",
        "extension": r.extension or "",
        "size_bytes": int(r.size_bytes or 0),
        "char_count": int(r.char_count or 0),
        "page_count": int(r.page_count or 0),
        "status": r.status or "ready",
        "error": r.error or "",
        "folder_id": getattr(r, "folder_id", None) or "",
        "created_at": r.created_at or "",
    }


def _folder_row(r: Any) -> dict[str, Any]:
    """Normalize a dossier_folders row into the API payload shape."""
    return {
        "id": r.id,
        "name": r.name or "",
        "description": getattr(r, "description", None) or "",
        "created_at": r.created_at or "",
    }


class UserRecord(BaseModel):
    """A persisted user account."""

    id: str
    email: str
    phone: str = ""
    name: str = ""
    role: Role = Role.USER
    tier: str = "gratuit"
    is_active: bool = True
    workspace_id: str = ""
    created_at: str = ""
    # AI credits (core.pricing); None = cycle not yet opened.
    credits_balance: Optional[float] = None
    credits_reset_at: str = ""
    tier_expires_at: str = ""


class UserPromptRecord(BaseModel):
    """One prompt saved for admin analytics."""

    id: int
    user_id: str
    email: str = ""
    prompt: str = ""
    source: str = ""  # search, chat, chat_stream, ws_chat
    session_id: str = ""
    created_at: str = ""
    metadata: dict[str, Any] = {}


class UserStore:
    """Account store backed by SQLAlchemy async; never breaks app boot."""

    #: Minimum seconds between two database init attempts after a failure.
    #: A transient outage (Postgres still booting after a stack restart) must
    #: not disable the store for the process lifetime — the next request past
    #: this delay retries, so the store self-heals instead of silently writing
    #: user data to a fallback store (or refusing work) until the next restart.
    _RETRY_AFTER_SECONDS = 30.0

    def __init__(self, settings: Settings):
        self.settings = settings
        self._engine: Any = None
        self._session_factory: Any = None
        self._db_ready = False
        self._db_attempted = False
        self._last_attempt = 0.0
        self._init_lock = asyncio.Lock()
        # In-memory mirror for persistent case memory, keyed by "<user_id>:<folder_id>"
        # so ownership is enforced by construction on every fallback read.
        self._case_memories: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Engine / schema bootstrap (lazy, never raises)
    # ------------------------------------------------------------------

    async def _ensure_db(self) -> bool:
        """Create the engine + tables on first use. False => dev-user-only.

        Failures are retried on demand (throttled to one attempt per
        ``_RETRY_AFTER_SECONDS``), never sticky for the process lifetime.
        """
        if self._db_ready:
            return True
        if self._db_attempted and time.monotonic() - self._last_attempt < self._RETRY_AFTER_SECONDS:
            return False
        async with self._init_lock:
            if self._db_ready:
                return True
            if self._db_attempted and time.monotonic() - self._last_attempt < self._RETRY_AFTER_SECONDS:
                return False
            self._db_attempted = True
            self._last_attempt = time.monotonic()
            try:
                from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

                urls = [self.settings.database_url]
                # Strict infra mode: silently falling back to a local SQLite
                # file is forbidden — the store stays unavailable and the
                # outage is reported via /ready instead.
                if not self.settings.strict_infra_enabled:
                    try:
                        data_dir = self.settings.ensure_data_dir()
                        fallback = f"sqlite+aiosqlite:///{(data_dir / 'users_fallback.db').as_posix()}"
                        if fallback not in urls:
                            urls.append(fallback)
                    except Exception:
                        pass
                for url in urls:
                    engine = None
                    try:
                        engine = create_async_engine(
                            url,
                            # Discard idle connections dropped by docker/NAT
                            # conntrack: without a pre-ping the first query on
                            # a dead socket hangs in TCP retransmission.
                            pool_pre_ping=True,
                            pool_recycle=1800,
                        )
                        async with engine.begin() as conn:
                            await conn.run_sync(metadata.create_all)
                        # Best-effort column migrations, one transaction per
                        # statement (a failed ALTER aborts Postgres txns).
                        from sqlalchemy import text

                        for statement in USER_MIGRATIONS:
                            try:
                                async with engine.begin() as conn:
                                    await conn.execute(text(statement))
                            except Exception:
                                pass  # duplicate column: already migrated
                        self._engine = engine
                        self._session_factory = async_sessionmaker(engine, expire_on_commit=False)
                        self._db_ready = True
                        return True
                    except Exception:
                        if engine is not None:
                            try:
                                await engine.dispose()
                            except Exception:
                                pass
                logger.warning("user store unavailable (no reachable database); dev-user-only mode")
                return False
            except Exception:
                logger.warning("user store initialisation failed; dev-user-only mode", exc_info=True)
                return False

    @property
    def is_available(self) -> bool:
        """True once a working database has been initialised."""
        return self._db_ready

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_record(row: Any) -> UserRecord:
        return UserRecord(
            id=row.id,
            email=row.email or "",
            # getattr: rows from a not-yet-migrated database lack this column
            phone=getattr(row, "phone", "") or "",
            name=row.name or "",
            role=Role(row.role or Role.USER.value),
            tier=row.tier or "gratuit",
            is_active=bool(getattr(row, "is_active", True)),
            workspace_id=row.workspace_id or "",
            created_at=row.created_at or "",
            credits_balance=getattr(row, "credits_balance", None),
            credits_reset_at=getattr(row, "credits_reset_at", "") or "",
            tier_expires_at=getattr(row, "tier_expires_at", "") or "",
        )

    async def _get_by_email(self, email: str) -> Optional[UserRecord]:
        from sqlalchemy import select

        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.email == email.lower().strip()))).first()
        return self._row_to_record(row) if row else None

    async def _get_by_phone(self, phone: str) -> Optional[UserRecord]:
        from sqlalchemy import select

        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.phone == phone))).first()
        return self._row_to_record(row) if row else None

    async def create_user(self, email: str, password: str, name: str = "", phone: str = "") -> UserRecord:
        """Create an account plus its personal workspace.

        Always creates a ``Role.USER`` account; admin accounts cannot be
        registered through the public API. At least one login identifier
        (email or phone) is required. Raises ``UserAlreadyExistsError`` when
        the email or phone is taken and ``RuntimeError`` when no database is
        available.
        """
        if not await self._ensure_db():
            raise RuntimeError("user store unavailable")
        email = email.lower().strip()
        phone = normalize_phone(phone) if phone else ""
        if not email and not phone:
            raise ValueError("email or phone number required")
        if email and await self._get_by_email(email) is not None:
            raise UserAlreadyExistsError(f"an account already exists for '{email}'")
        if phone and await self._get_by_phone(phone) is not None:
            raise UserAlreadyExistsError(f"an account already exists for '{phone}'")

        user_id = uuid.uuid4().hex
        workspace_id = uuid.uuid4().hex
        now = _utcnow_iso()
        async with self._session_factory() as session:
            await session.execute(
                TABLES["workspaces"].insert(),
                {
                    "id": workspace_id,
                    "name": f"Espace {name.strip() or email or phone}",
                    "owner_id": user_id,
                    "created_at": now,
                },
            )
            await session.execute(
                TABLES["users"].insert(),
                {
                    "id": user_id,
                    # NULL (not "") for phone-only accounts: the UNIQUE
                    # constraint on email must not collide across them.
                    "email": email or None,
                    "phone": phone,
                    "name": name.strip(),
                    "password_hash": hash_password(password),
                    "role": Role.USER.value,
                    "tier": "gratuit",
                    "is_active": 1,
                    "workspace_id": workspace_id,
                    "created_at": now,
                },
            )
            await session.commit()
        return UserRecord(
            id=user_id,
            email=email,
            phone=phone,
            name=name.strip(),
            role=Role.USER,
            tier="gratuit",
            workspace_id=workspace_id,
            created_at=now,
        )

    async def authenticate(self, identifier: str, password: str) -> Optional[UserRecord]:
        """Return the user when identifier+password match, else None.

        The identifier is the account's email or phone number (the login
        form accepts both).
        """
        if not await self._ensure_db():
            return None
        from sqlalchemy import or_, select

        email = identifier.lower().strip()
        phone = normalize_phone(identifier)
        conditions = [TABLES["users"].c.email == email]
        if phone:
            conditions.append(TABLES["users"].c.phone == phone)
        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(or_(*conditions)))).first()
        if row is None or not bool(getattr(row, "is_active", True)):
            return None
        if not verify_password(password, row.password_hash or ""):
            return None
        return self._row_to_record(row)

    async def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        """Load a user by primary key (None when missing or DB down)."""
        if not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.id == user_id))).first()
        return self._row_to_record(row) if row else None

    async def find_by_identifier(self, identifier: str) -> Optional[UserRecord]:
        """Look up a user by email or phone WITHOUT a password check.

        Used by the password-reset flow; callers must not reveal whether a
        match was found (enumeration).
        """
        if not await self._ensure_db():
            return None
        from sqlalchemy import or_, select

        email = identifier.lower().strip()
        phone = normalize_phone(identifier)
        conditions = [TABLES["users"].c.email == email]
        if phone:
            conditions.append(TABLES["users"].c.phone == phone)
        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(or_(*conditions)))).first()
        return self._row_to_record(row) if row else None

    async def list_users(self, limit: int = 500) -> list[UserRecord]:
        """All accounts, newest first.

        Degraded dev-user-only mode returns just the dev admin record so the
        admin dashboard still shows the one usable account.
        """
        if not await self._ensure_db():
            return [
                UserRecord(id="admin", email="admin", name="admin", role=Role.ADMIN, tier="cabinet")
            ]
        from sqlalchemy import select

        t = TABLES["users"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(t).order_by(t.c.created_at.desc()).limit(limit))
            ).all()
        return [self._row_to_record(row) for row in rows]

    async def get_workspace_name(self, workspace_id: str) -> str:
        """Workspace display name ("" when missing or DB down)."""
        if not workspace_id or not await self._ensure_db():
            return ""
        from sqlalchemy import select

        t = TABLES["workspaces"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t.c.name).where(t.c.id == workspace_id))).first()
        return (row.name or "") if row else ""

    async def count_admins(self) -> int:
        """Number of admin accounts in the DB (0 when DB down)."""
        if not await self._ensure_db():
            return 0
        from sqlalchemy import func, select

        t = TABLES["users"]
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(func.count()).where(t.c.role == Role.ADMIN.value, t.c.is_active == 1)
                )
            ).first()
        return int(row[0]) if row else 0

    async def has_admin(self) -> bool:
        """True if at least one admin account exists."""
        return await self.count_admins() > 0

    async def set_tier(self, user_id: str, tier: str, *, days: int = 30) -> None:
        """Change a user's subscription tier and open a fresh credit cycle.

        Used by admin grants and by the payment webhook: the new tier's
        allotment is available immediately and the paid tier expires ``days``
        from now (gratuit never expires).
        """
        if not await self._ensure_db():
            return None
        from datetime import timedelta

        from sqlalchemy import update

        tier_value = (tier or "").strip().lower()
        allotment = catalog.get_tier(tier_value, settings=self.settings).get("monthly_credits", 0)
        expires = "" if tier_value == "gratuit" else (_utcnow_dt() + timedelta(days=days)).isoformat()
        t = TABLES["users"]
        async with self._session_factory() as session:
            await session.execute(
                update(t)
                .where(t.c.id == user_id)
                .values(
                    tier=tier_value,
                    tier_expires_at=expires,
                    credits_balance=float(allotment),
                    credits_reset_at=(_utcnow_dt() + timedelta(days=30)).isoformat(),
                )
            )
            await session.commit()

    async def get_credit_state(self, user_id: str) -> Optional[dict[str, Any]]:
        """Credit balance/cycle for one user, lazily (re)initialised.

        Opens the tier's 30-day cycle on first use, renews the allotment once
        the cycle elapsed, and downgrades an expired paid tier to gratuit.
        Returns None when the DB is down or the user is unknown — callers must
        treat None as "do not enforce" so a metering outage never blocks the
        answer path.
        """
        if not user_id or not await self._ensure_db():
            return None
        from datetime import timedelta

        from sqlalchemy import select, update

        t = TABLES["users"]
        try:
            async with self._session_factory() as session:
                row = (await session.execute(select(t).where(t.c.id == user_id))).first()
                if row is None:
                    return None
                now = _utcnow_dt()
                now_iso = now.isoformat()
                updates: dict[str, Any] = {}
                tier = (row.tier or "gratuit").strip().lower()
                expires = getattr(row, "tier_expires_at", "") or ""
                if tier != "gratuit" and expires and expires <= now_iso:
                    tier = "gratuit"
                    updates["tier"] = "gratuit"
                    updates["tier_expires_at"] = ""
                allotment = float(
                    catalog.get_tier(tier, settings=self.settings).get("monthly_credits", 0) or 0
                )
                balance = getattr(row, "credits_balance", None)
                reset_at = getattr(row, "credits_reset_at", "") or ""
                # A downgrade reopens the cycle at the gratuit allotment rather
                # than keeping a paid-tier balance until the old reset date.
                if "tier" in updates or balance is None or (reset_at and reset_at <= now_iso):
                    balance = allotment
                    reset_at = (now + timedelta(days=30)).isoformat()
                    updates["credits_balance"] = balance
                    updates["credits_reset_at"] = reset_at
                if updates:
                    await session.execute(update(t).where(t.c.id == user_id).values(**updates))
                    await session.commit()
                return {
                    "balance": float(balance),
                    "reset_at": reset_at,
                    "tier": tier,
                    "monthly_credits": allotment,
                }
        except Exception:
            logger.warning("get_credit_state failed", exc_info=True)
            return None

    async def set_role(self, user_id: str, role: str) -> bool:
        """Update a user's role; False on unknown role, missing user or DB down."""
        try:
            role_value = Role(role).value
        except ValueError:
            return False
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        t = TABLES["users"]
        async with self._session_factory() as session:
            result = await session.execute(update(t).where(t.c.id == user_id).values(role=role_value))
            await session.commit()
        return bool(result.rowcount)

    async def set_active(self, user_id: str, active: bool) -> bool:
        """Set the account's active flag; False on missing user or DB down."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        t = TABLES["users"]
        async with self._session_factory() as session:
            result = await session.execute(
                update(t).where(t.c.id == user_id).values(is_active=1 if active else 0)
            )
            await session.commit()
        return bool(result.rowcount)

    async def set_password(self, user_id: str, new_password: str) -> bool:
        """Replace a user's password hash; False on missing user or DB down."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        t = TABLES["users"]
        async with self._session_factory() as session:
            result = await session.execute(
                update(t).where(t.c.id == user_id).values(password_hash=hash_password(new_password))
            )
            await session.commit()
        return bool(result.rowcount)

    async def update_profile(self, user_id: str, *, name: str, phone: str, email: str) -> bool:
        """Update display name, phone and email (stored lowercased).

        False on missing user or DB down. Raises ValueError("email_taken") /
        ValueError("phone_taken") when the new identifier belongs to another
        account, so the API can answer 409.
        """
        if not await self._ensure_db():
            return False
        from sqlalchemy import select, update

        email = email.strip().lower()
        phone = phone.strip()
        t = TABLES["users"]
        async with self._session_factory() as session:
            if email:
                clash = (
                    await session.execute(
                        select(t.c.id).where(t.c.email == email, t.c.id != user_id)
                    )
                ).first()
                if clash:
                    raise ValueError("email_taken")
            if phone:
                clash = (
                    await session.execute(
                        select(t.c.id).where(t.c.phone == phone, t.c.id != user_id)
                    )
                ).first()
                if clash:
                    raise ValueError("phone_taken")
            result = await session.execute(
                update(t)
                .where(t.c.id == user_id)
                .values(name=name.strip(), phone=phone, email=email)
            )
            await session.commit()
        return bool(result.rowcount)

    async def delete_user(self, user_id: str) -> bool:
        """Delete an account and its rows in this store's own tables.

        Removes the user, their personal workspace, usage rows, the
        prompt audit rows, bookmarks and public share snapshots. Per-user
        memory/chat history is the memory store's responsibility (the auth
        router purges it best-effort via ``MemoryStore``). False when the
        user does not exist or DB down.
        """
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete

        async with self._session_factory() as session:
            result = await session.execute(delete(TABLES["users"]).where(TABLES["users"].c.id == user_id))
            if not result.rowcount:
                await session.rollback()
                return False
            await session.execute(delete(TABLES["workspaces"]).where(TABLES["workspaces"].c.owner_id == user_id))
            await session.execute(delete(TABLES["usage"]).where(TABLES["usage"].c.user_id == user_id))
            await session.execute(
                delete(TABLES["user_prompts"]).where(TABLES["user_prompts"].c.user_id == user_id)
            )
            await session.execute(delete(TABLES["bookmarks"]).where(TABLES["bookmarks"].c.user_id == user_id))
            await session.execute(
                delete(TABLES["user_dossiers"]).where(TABLES["user_dossiers"].c.user_id == user_id)
            )
            await session.execute(
                delete(TABLES["shared_answers"]).where(TABLES["shared_answers"].c.user_id == user_id)
            )
            await session.execute(
                delete(TABLES["push_tokens"]).where(TABLES["push_tokens"].c.user_id == user_id)
            )
            await session.execute(
                delete(TABLES["chat_attachments"]).where(TABLES["chat_attachments"].c.user_id == user_id)
            )
            await session.execute(
                delete(TABLES["case_memories"]).where(TABLES["case_memories"].c.user_id == user_id)
            )
            await session.commit()
        prefix = f"{user_id}:"
        for key in [k for k in self._case_memories if k.startswith(prefix)]:
            self._case_memories.pop(key, None)
        return True

    # ------------------------------------------------------------------
    # Bookmarks & shared answers
    # ------------------------------------------------------------------

    async def add_bookmark(
        self, user_id: str, query: str, answer: str, confidence: float, session_id: str = ""
    ) -> Optional[dict[str, Any]]:
        """Save an answer snapshot; returns the record (None when DB down)."""
        if not await self._ensure_db():
            return None
        record = {
            "id": uuid.uuid4().hex,
            "user_id": user_id,
            "query": query,
            "answer": answer,
            "confidence": confidence,
            "session_id": session_id,
            "created_at": _utcnow_iso(),
        }
        async with self._session_factory() as session:
            await session.execute(TABLES["bookmarks"].insert(), record)
            await session.commit()
        return record

    async def list_bookmarks(self, user_id: str) -> list[dict[str, Any]]:
        """Newest-first bookmarks of one user ([] when DB down)."""
        if not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["bookmarks"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(t).where(t.c.user_id == user_id).order_by(t.c.created_at.desc())
                )
            ).all()
        return [
            {
                "id": r.id,
                "query": r.query or "",
                "answer": r.answer or "",
                "confidence": float(r.confidence or 0),
                "session_id": r.session_id or "",
                "created_at": r.created_at or "",
            }
            for r in rows
        ]

    async def delete_bookmark(self, user_id: str, bookmark_id: str) -> bool:
        """Owner-scoped delete; False when not found/foreign or DB down."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete

        t = TABLES["bookmarks"]
        async with self._session_factory() as session:
            result = await session.execute(
                delete(t).where(t.c.id == bookmark_id).where(t.c.user_id == user_id)
            )
            await session.commit()
        return bool(result.rowcount)

    # ------------------------------------------------------------------
    # User dossiers (personal documents for AI analysis)
    # ------------------------------------------------------------------

    async def add_dossier(self, user_id: str, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Insert one dossier index row; returns it (None when DB down)."""
        if not await self._ensure_db():
            return None
        row = {
            "id": record.get("id") or uuid.uuid4().hex,
            "user_id": user_id,
            "folder_id": record.get("folder_id", ""),
            "name": record.get("name", ""),
            "original_name": record.get("original_name", ""),
            "extension": record.get("extension", ""),
            "size_bytes": int(record.get("size_bytes", 0)),
            "char_count": int(record.get("char_count", 0)),
            "page_count": int(record.get("page_count", 0)),
            "status": record.get("status", "ready"),
            "error": record.get("error", ""),
            "created_at": _utcnow_iso(),
        }
        async with self._session_factory() as session:
            await session.execute(TABLES["user_dossiers"].insert(), row)
            await session.commit()
        return row

    async def list_dossiers(self, user_id: str, folder_id: Optional[str] = None) -> list[dict[str, Any]]:
        """Newest-first dossiers of one user ([] when DB down).

        ``folder_id=None`` lists everything; ``""`` lists only unfiled
        documents; any other value lists one folder's documents.
        """
        if not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["user_dossiers"]
        stmt = select(t).where(t.c.user_id == user_id)
        if folder_id is not None:
            stmt = stmt.where(t.c.folder_id == folder_id)
        async with self._session_factory() as session:
            rows = (await session.execute(stmt.order_by(t.c.created_at.desc()))).all()
        return [_dossier_row(r) for r in rows]

    async def get_dossier(self, user_id: str, dossier_id: str) -> Optional[dict[str, Any]]:
        """Owner-scoped lookup; None when not found/foreign or DB down."""
        if not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["user_dossiers"]
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(t).where(t.c.id == dossier_id).where(t.c.user_id == user_id)
                )
            ).first()
        return _dossier_row(row) if row is not None else None

    async def delete_dossier(self, user_id: str, dossier_id: str) -> bool:
        """Owner-scoped delete; False when not found/foreign or DB down."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete

        t = TABLES["user_dossiers"]
        async with self._session_factory() as session:
            result = await session.execute(
                delete(t).where(t.c.id == dossier_id).where(t.c.user_id == user_id)
            )
            await session.commit()
        return bool(result.rowcount)

    async def update_dossier_folder(self, user_id: str, dossier_id: str, folder_id: str) -> bool:
        """Move one dossier into a folder ("" = unfiled); owner-scoped."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        t = TABLES["user_dossiers"]
        async with self._session_factory() as session:
            result = await session.execute(
                update(t)
                .where(t.c.id == dossier_id)
                .where(t.c.user_id == user_id)
                .values(folder_id=folder_id)
            )
            await session.commit()
        return bool(result.rowcount)

    # ------------------------------------------------------------------
    # Dossier folders (cases grouping several documents)
    # ------------------------------------------------------------------

    async def add_folder(self, user_id: str, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Insert one folder row; returns it (None when DB down)."""
        if not await self._ensure_db():
            return None
        row = {
            "id": record.get("id") or uuid.uuid4().hex,
            "user_id": user_id,
            "name": record.get("name", ""),
            "description": record.get("description", ""),
            "created_at": _utcnow_iso(),
        }
        async with self._session_factory() as session:
            await session.execute(TABLES["dossier_folders"].insert(), row)
            await session.commit()
        return row

    async def list_folders(self, user_id: str) -> list[dict[str, Any]]:
        """Newest-first folders of one user, each with its document count."""
        if not await self._ensure_db():
            return []
        from sqlalchemy import func, select

        folders = TABLES["dossier_folders"]
        docs = TABLES["user_dossiers"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(folders)
                    .where(folders.c.user_id == user_id)
                    .order_by(folders.c.created_at.desc())
                )
            ).all()
            counts = (
                await session.execute(
                    select(docs.c.folder_id, func.count())
                    .where(docs.c.user_id == user_id)
                    .group_by(docs.c.folder_id)
                )
            ).all()
        count_by_folder = {r[0]: int(r[1]) for r in counts}
        return [
            {**_folder_row(r), "document_count": count_by_folder.get(r.id, 0)} for r in rows
        ]

    async def get_folder(self, user_id: str, folder_id: str) -> Optional[dict[str, Any]]:
        """Owner-scoped lookup; None when not found/foreign or DB down."""
        if not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["dossier_folders"]
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(t).where(t.c.id == folder_id).where(t.c.user_id == user_id)
                )
            ).first()
        return _folder_row(row) if row is not None else None

    async def update_folder(
        self, user_id: str, folder_id: str, *, name: Optional[str] = None, description: Optional[str] = None
    ) -> bool:
        """Rename/redescribe one folder; owner-scoped."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        values: dict[str, Any] = {}
        if name is not None:
            values["name"] = name
        if description is not None:
            values["description"] = description
        if not values:
            return True
        t = TABLES["dossier_folders"]
        async with self._session_factory() as session:
            result = await session.execute(
                update(t).where(t.c.id == folder_id).where(t.c.user_id == user_id).values(**values)
            )
            await session.commit()
        return bool(result.rowcount)

    async def delete_folder(self, user_id: str, folder_id: str, *, delete_documents: bool) -> Optional[list[str]]:
        """Delete one folder; returns the ids of documents to remove from disk.

        With ``delete_documents=False`` the folder's documents become unfiled
        (folder_id reset to ""); with True their rows are deleted too and the
        caller removes their files. None when DB down.
        """
        if not await self._ensure_db():
            return None
        from sqlalchemy import delete, select, update

        folders = TABLES["dossier_folders"]
        docs = TABLES["user_dossiers"]
        async with self._session_factory() as session:
            owned = (
                await session.execute(
                    select(docs.c.id).where(docs.c.user_id == user_id).where(docs.c.folder_id == folder_id)
                )
            ).all()
            doc_ids = [r[0] for r in owned]
            if delete_documents:
                await session.execute(
                    delete(docs).where(docs.c.user_id == user_id).where(docs.c.folder_id == folder_id)
                )
            else:
                await session.execute(
                    update(docs)
                    .where(docs.c.user_id == user_id)
                    .where(docs.c.folder_id == folder_id)
                    .values(folder_id="")
                )
                doc_ids = []
            result = await session.execute(
                delete(folders).where(folders.c.id == folder_id).where(folders.c.user_id == user_id)
            )
            await session.execute(
                delete(TABLES["case_memories"])
                .where(TABLES["case_memories"].c.folder_id == folder_id)
                .where(TABLES["case_memories"].c.user_id == user_id)
            )
            await session.commit()
        self._case_memories.pop(f"{user_id}:{folder_id}", None)
        if not result.rowcount:
            return []
        return doc_ids

    # ------------------------------------------------------------------
    # Persistent case memory ("mémoire d'affaire") per folder
    # ------------------------------------------------------------------

    async def get_case_memory(self, user_id: str, folder_id: str) -> Optional[dict[str, Any]]:
        """Owner-scoped load of one case memory record.

        Returns ``{"folder_id": ..., "data": {...}, "updated_at": ...}`` or None.
        Falls back to the owner-keyed in-memory mirror when the DB is down.
        """
        key = f"{user_id}:{folder_id}"
        mirror = self._case_memories.get(key)
        try:
            if await self._ensure_db():
                from sqlalchemy import select

                t = TABLES["case_memories"]
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(t).where(t.c.id == key).where(t.c.user_id == user_id)
                        )
                    ).first()
                if row is not None and row.data:
                    try:
                        parsed = json.loads(row.data)
                    except Exception:
                        parsed = None
                    if isinstance(parsed, dict):
                        record = {
                            "id": row.id,
                            "folder_id": row.folder_id,
                            "user_id": row.user_id,
                            "data": parsed,
                            "updated_at": row.updated_at or "",
                        }
                        self._case_memories[key] = record
                        return record
        except Exception:
            logger.warning("case memory DB read failed; using mirror", exc_info=True)
        return dict(mirror) if mirror is not None else None

    async def save_case_memory(self, user_id: str, folder_id: str, data: dict[str, Any]) -> bool:
        """Upsert one case memory record (owner-scoped by composite key)."""
        key = f"{user_id}:{folder_id}"
        now = _utcnow_iso()
        self._case_memories[key] = {
            "id": key,
            "folder_id": folder_id,
            "user_id": user_id,
            "data": data,
            "updated_at": now,
        }
        try:
            if await self._ensure_db():
                from sqlalchemy import delete

                t = TABLES["case_memories"]
                async with self._session_factory() as session:
                    await session.execute(delete(t).where(t.c.id == key).where(t.c.user_id == user_id))
                    await session.execute(
                        t.insert(),
                        {
                            "id": key,
                            "user_id": user_id,
                            "folder_id": folder_id,
                            "data": json.dumps(data, ensure_ascii=False, default=str),
                            "updated_at": now,
                        },
                    )
                    await session.commit()
                return True
        except Exception:
            logger.warning("case memory DB save failed; mirror kept", exc_info=True)
        return False

    async def delete_case_memory(self, user_id: str, folder_id: str) -> bool:
        key = f"{user_id}:{folder_id}"
        self._case_memories.pop(key, None)
        try:
            if await self._ensure_db():
                from sqlalchemy import delete

                t = TABLES["case_memories"]
                async with self._session_factory() as session:
                    await session.execute(delete(t).where(t.c.id == key).where(t.c.user_id == user_id))
                    await session.commit()
                return True
        except Exception:
            logger.warning("case memory DB delete failed", exc_info=True)
        return False

    async def create_share(
        self, user_id: str, query: str, answer: str, citations_json: str, confidence: float
    ) -> Optional[str]:
        """Create a public read-only share token for one answer."""
        if not await self._ensure_db():
            return None
        import secrets as _secrets

        token = _secrets.token_urlsafe(16)
        async with self._session_factory() as session:
            await session.execute(
                TABLES["shared_answers"].insert(),
                {
                    "token": token,
                    "user_id": user_id,
                    "query": query,
                    "answer": answer,
                    "citations_json": citations_json,
                    "confidence": confidence,
                    "created_at": _utcnow_iso(),
                },
            )
            await session.commit()
        return token

    async def get_share(self, token: str) -> Optional[dict[str, Any]]:
        """Fetch a shared answer by token (None when unknown or DB down)."""
        if not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["shared_answers"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.token == token))).first()
        if row is None:
            return None
        return {
            "query": row.query or "",
            "answer": row.answer or "",
            "citations_json": row.citations_json or "",
            "confidence": float(row.confidence or 0),
            "created_at": row.created_at or "",
        }

    async def count_shares(self, user_id: str) -> int:
        """Number of share tokens of one user (0 when DB down)."""
        if not await self._ensure_db():
            return 0
        from sqlalchemy import func, select

        t = TABLES["shared_answers"]
        async with self._session_factory() as session:
            result = await session.execute(
                select(func.count()).select_from(t).where(t.c.user_id == user_id)
            )
            return int(result.scalar() or 0)

    async def delete_share(self, user_id: str, token: str) -> bool:
        """Delete one share token (owner-scoped); False when unknown/DB down."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete

        t = TABLES["shared_answers"]
        async with self._session_factory() as session:
            result = await session.execute(
                delete(t).where(t.c.token == token, t.c.user_id == user_id)
            )
            await session.commit()
            return bool(result.rowcount)

    # ------------------------------------------------------------------
    # Push tokens
    # ------------------------------------------------------------------

    async def register_push_token(self, user_id: str, token: str, device_id: str = "") -> bool:
        """Upsert an Expo push token (idempotent per token; rebinds owner)."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete, select

        t = TABLES["push_tokens"]
        async with self._session_factory() as session:
            existing = (
                await session.execute(select(t.c.user_id).where(t.c.token == token))
            ).first()
            if existing is not None and existing.user_id != user_id:
                await session.execute(delete(t).where(t.c.token == token))
            await session.execute(delete(t).where(t.c.token == token).where(t.c.user_id == user_id))
            await session.execute(
                t.insert(),
                {"token": token, "user_id": user_id, "device_id": device_id, "created_at": _utcnow_iso()},
            )
            await session.commit()
        return True

    async def delete_push_token(self, user_id: str, token: str) -> bool:
        """Owner-scoped token removal (logout on a device)."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import delete

        t = TABLES["push_tokens"]
        async with self._session_factory() as session:
            result = await session.execute(
                delete(t).where(t.c.token == token).where(t.c.user_id == user_id)
            )
            await session.commit()
        return bool(result.rowcount)

    async def delete_push_token_unscoped(self, token: str) -> None:
        """Drop a dead token (Expo reports DeviceNotRegistered)."""
        if not await self._ensure_db():
            return
        from sqlalchemy import delete

        t = TABLES["push_tokens"]
        async with self._session_factory() as session:
            await session.execute(delete(t).where(t.c.token == token))
            await session.commit()

    async def list_push_tokens(self) -> list[str]:
        """All registered Expo push tokens ([] when DB down)."""
        if not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["push_tokens"]
        async with self._session_factory() as session:
            rows = (await session.execute(select(t.c.token))).all()
        return [r.token for r in rows]

    async def list_push_tokens_for_user(self, user_id: str) -> list[str]:
        """Expo push tokens of one user ([] when DB down).

        Private events (a chat answer ready after the app was suspended) must
        reach only the asking user's devices — never the whole fleet.
        """
        if not user_id or not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["push_tokens"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(t.c.token).where(t.c.user_id == user_id))
            ).all()
        return [r.token for r in rows]

    # ------------------------------------------------------------------
    # Payments (subscription purchases via Yengapay)
    # ------------------------------------------------------------------

    @staticmethod
    def _payment_row(r: Any) -> dict[str, Any]:
        """Normalize a payments row into the API payload shape (no raw_json)."""
        return {
            "id": r.id,
            "user_id": r.user_id or "",
            "reference": r.reference or "",
            "intent_id": r.intent_id or "",
            "tier_target": r.tier_target or "",
            "amount_xof": int(r.amount_xof or 0),
            "status": r.status or "pending",
            "checkout_url": r.checkout_url or "",
            "transaction_id": getattr(r, "transaction_id", "") or "",
            "created_at": r.created_at or "",
            "paid_at": getattr(r, "paid_at", "") or "",
        }

    async def create_payment(self, user_id: str, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Insert one pending purchase; returns it (None when DB down)."""
        if not await self._ensure_db():
            return None
        row = {
            "id": record.get("id") or uuid.uuid4().hex,
            "user_id": user_id,
            "reference": record["reference"],
            "intent_id": record.get("intent_id", ""),
            "tier_target": record.get("tier_target", ""),
            "amount_xof": int(record.get("amount_xof", 0)),
            "status": "pending",
            "checkout_url": record.get("checkout_url", ""),
            "transaction_id": "",
            "raw_json": record.get("raw_json", ""),
            "created_at": _utcnow_iso(),
            "paid_at": "",
        }
        async with self._session_factory() as session:
            await session.execute(TABLES["payments"].insert(), row)
            await session.commit()
        return {k: v for k, v in row.items() if k != "raw_json"}

    async def get_payment_by_reference(self, reference: str) -> Optional[dict[str, Any]]:
        """Look up one purchase by its merchant reference (None when missing)."""
        if not reference or not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["payments"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.reference == reference))).first()
        return self._payment_row(row) if row else None

    async def get_payment_for_user(self, payment_id: str, user_id: str) -> Optional[dict[str, Any]]:
        """Owner-scoped lookup; None when not found/foreign or DB down."""
        if not payment_id or not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["payments"]
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(t).where(t.c.id == payment_id).where(t.c.user_id == user_id)
                )
            ).first()
        return self._payment_row(row) if row else None

    async def list_payments(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Newest-first purchases of one user ([] when DB down)."""
        if not user_id or not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["payments"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(t).where(t.c.user_id == user_id).order_by(t.c.created_at.desc()).limit(limit)
                )
            ).all()
        return [self._payment_row(r) for r in rows]

    async def update_payment_checkout(
        self,
        payment_id: str,
        *,
        checkout_url: str,
        intent_id: str = "",
        raw_json: str = "",
    ) -> bool:
        """Attach the hosted-checkout URL (and provider intent id) to a row."""
        if not await self._ensure_db():
            return False
        from sqlalchemy import update

        t = TABLES["payments"]
        async with self._session_factory() as session:
            result = await session.execute(
                update(t)
                .where(t.c.id == payment_id)
                .values(checkout_url=checkout_url, intent_id=intent_id, raw_json=raw_json)
            )
            await session.commit()
        return bool(result.rowcount)

    async def transition_payment_status(
        self,
        reference: str,
        status: str,
        *,
        transaction_id: str = "",
        raw_json: str = "",
    ) -> tuple[Optional[dict[str, Any]], bool]:
        """Status update with idempotency: returns (row, transitioned).

        ``paid`` is terminal — a paid row never transitions again (replay of a
        DONE webhook must not re-grant the tier). failed/cancelled rows may
        still transition to paid (the user can retry on the same checkout
        link). Unknown references return (None, False).
        """
        if not reference or status not in ("pending", "paid", "failed", "cancelled"):
            return None, False
        if not await self._ensure_db():
            return None, False
        from sqlalchemy import select, update

        t = TABLES["payments"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.reference == reference))).first()
            if row is None:
                return None, False
            current = row.status or "pending"
            if current == "paid" or current == status:
                return self._payment_row(row), False
            values: dict[str, Any] = {"status": status}
            if transaction_id:
                values["transaction_id"] = transaction_id
            if raw_json:
                values["raw_json"] = raw_json
            if status == "paid":
                values["paid_at"] = _utcnow_iso()
            await session.execute(update(t).where(t.c.id == row.id).values(**values))
            await session.commit()
            updated = self._payment_row(row)
            updated.update({k: v for k, v in values.items() if k != "raw_json"})
            return updated, True

    # ------------------------------------------------------------------
    # Chat attachments (pro/cabinet uploads, short-lived)
    # ------------------------------------------------------------------

    @staticmethod
    def _attachment_row(r: Any) -> dict[str, Any]:
        return {
            "id": r.id,
            "user_id": r.user_id,
            "name": r.name or "",
            "kind": r.kind or "",
            "mime": r.mime or "",
            "size_bytes": int(r.size_bytes or 0),
            "status": r.status or "ready",
            "error": r.error or "",
            "text": r.text or "",
            "char_count": int(r.char_count or 0),
            "created_at": r.created_at or "",
        }

    async def add_attachment(self, user_id: str, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Insert one chat attachment row; returns it (None when DB down)."""
        if not await self._ensure_db():
            return None
        row = {
            "id": record.get("id") or uuid.uuid4().hex,
            "user_id": user_id,
            "name": record.get("name", ""),
            "kind": record.get("kind", ""),
            "mime": record.get("mime", ""),
            "size_bytes": int(record.get("size_bytes", 0)),
            "status": record.get("status", "ready"),
            "error": record.get("error", ""),
            "text": record.get("text", ""),
            "char_count": int(record.get("char_count", 0)),
            "created_at": _utcnow_iso(),
        }
        async with self._session_factory() as session:
            await session.execute(TABLES["chat_attachments"].insert(), row)
            await session.commit()
        return row

    async def get_attachments(self, user_id: str, ids: list[str]) -> list[dict[str, Any]]:
        """Owner-scoped lookup of several attachments ([] when DB down)."""
        if not ids or not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["chat_attachments"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(t).where(t.c.user_id == user_id).where(t.c.id.in_(ids))
                )
            ).all()
        return [self._attachment_row(r) for r in rows]

    async def delete_expired_attachments(self, ttl_hours: int) -> int:
        """Remove attachment rows older than the TTL; returns the count."""
        if not await self._ensure_db():
            return 0
        from sqlalchemy import delete

        cutoff = datetime.fromtimestamp(
            time.time() - max(1, ttl_hours) * 3600, tz=timezone.utc
        ).isoformat()
        async with self._session_factory() as session:
            result = await session.execute(
                delete(TABLES["chat_attachments"]).where(
                    TABLES["chat_attachments"].c.created_at < cutoff
                )
            )
            await session.commit()
        return int(result.rowcount or 0)

    # ------------------------------------------------------------------
    # Token metering (per-day usage rows)
    # ------------------------------------------------------------------

    async def record_usage(self, user_id: str, tokens_in: int, tokens_out: int, *, credits: float = 0.0) -> None:
        """Upsert today's usage row: add tokens + credits, count one request.

        ``credits`` is the AI-credit cost of the request (core.pricing); it is
        also debited from the user's balance (floored at 0) in the same
        transaction, opening the credit cycle first when needed. No-op when
        the DB is down or no user is identified — metering must never break
        the answer path. Zero-token calls still count the request (token-less
        metering, e.g. audio transcription).
        """
        if not user_id:
            return
        if not await self._ensure_db():
            return
        from datetime import date

        from sqlalchemy import select, update

        today = date.today()
        t = TABLES["usage"]
        try:
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(t).where(t.c.user_id == user_id).where(t.c.day == today)
                    )
                ).first()
                if row is None:
                    await session.execute(
                        t.insert(),
                        {
                            "user_id": user_id,
                            "day": today,
                            "tokens_in": max(0, tokens_in),
                            "tokens_out": max(0, tokens_out),
                            "requests": 1,
                            "credits": max(0.0, credits),
                        },
                    )
                else:
                    await session.execute(
                        update(t)
                        .where(t.c.id == row.id)
                        .values(
                            tokens_in=row.tokens_in + max(0, tokens_in),
                            tokens_out=row.tokens_out + max(0, tokens_out),
                            requests=row.requests + 1,
                            credits=(getattr(row, "credits", 0.0) or 0.0) + max(0.0, credits),
                        )
                    )
                if credits > 0:
                    await self._debit_credits(session, user_id, credits)
                await session.commit()
        except Exception:
            logger.warning("record_usage failed", exc_info=True)

    async def _debit_credits(self, session: Any, user_id: str, credits: float) -> None:
        """Subtract ``credits`` from the user's balance inside ``session``.

        Opens the cycle at the tier allotment first when the balance was never
        initialised, so a debit never leaves the column NULL.
        """
        from sqlalchemy import select, update

        t = TABLES["users"]
        row = (await session.execute(select(t).where(t.c.id == user_id))).first()
        if row is None:
            return
        balance = getattr(row, "credits_balance", None)
        if balance is None:
            tier = (row.tier or "gratuit").strip().lower()
            balance = float(catalog.get_tier(tier, settings=self.settings).get("monthly_credits", 0) or 0)
        await session.execute(
            update(t)
            .where(t.c.id == user_id)
            .values(credits_balance=max(0.0, float(balance) - credits))
        )

    async def get_usage(self, user_id: str, days: int = 30) -> list[dict[str, Any]]:
        """Per-day usage rows, most recent first ([] when DB down)."""
        if not user_id or not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = TABLES["usage"]
        try:
            async with self._session_factory() as session:
                rows = (
                    await session.execute(
                        select(t).where(t.c.user_id == user_id).order_by(t.c.day.desc()).limit(days)
                    )
                ).all()
        except Exception:
            logger.warning("get_usage failed", exc_info=True)
            return []
        return [
            {
                "day": r.day.isoformat() if r.day else "",
                "tokens_in": r.tokens_in or 0,
                "tokens_out": r.tokens_out or 0,
                "requests": r.requests or 0,
            }
            for r in rows
        ]

    async def list_usage(self, days: int = 30) -> list[dict[str, Any]]:
        """Usage rows joined with user emails over the last `days` days.

        Most recent first; ``[]`` in degraded dev-user-only mode.
        """
        if not await self._ensure_db():
            return []
        from datetime import date, timedelta

        from sqlalchemy import select

        usage_t = TABLES["usage"]
        users_t = TABLES["users"]
        since = date.today() - timedelta(days=max(0, days - 1))
        stmt = (
            select(
                usage_t.c.user_id,
                users_t.c.email,
                usage_t.c.day,
                usage_t.c.tokens_in,
                usage_t.c.tokens_out,
                usage_t.c.requests,
            )
            .select_from(usage_t.join(users_t, usage_t.c.user_id == users_t.c.id))
            .where(usage_t.c.day >= since)
            .order_by(usage_t.c.day.desc())
        )
        try:
            async with self._session_factory() as session:
                rows = (await session.execute(stmt)).all()
        except Exception:
            logger.warning("list_usage failed", exc_info=True)
            return []
        return [
            {
                "user_id": r.user_id,
                "email": r.email or "",
                "day": r.day.isoformat() if r.day else "",
                "tokens_in": r.tokens_in or 0,
                "tokens_out": r.tokens_out or 0,
                "requests": r.requests or 0,
            }
            for r in rows
        ]

    async def get_today_usage(self, user_id: str) -> dict[str, int]:
        """Today's totals (zeros when DB down — never blocks the caller)."""
        rows = await self.get_usage(user_id, days=1)
        if rows:
            return rows[0]  # type: ignore[return-value]
        return {"tokens_in": 0, "tokens_out": 0, "requests": 0}

    # ------------------------------------------------------------------
    # Prompt audit trail (admin "Recherches" tab)
    # ------------------------------------------------------------------

    async def record_prompt(
        self,
        user_id: str,
        prompt: str,
        *,
        source: str,
        session_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        """Persist a user prompt best-effort; never raises."""
        if not user_id or not prompt:
            return
        if not await self._ensure_db():
            return
        email = ""
        try:
            record = await self.get_by_id(user_id)
            if record is not None:
                email = record.email or record.name or user_id
        except Exception:
            pass
        if not email:
            email = user_id
        t = TABLES["user_prompts"]
        try:
            async with self._session_factory() as session:
                await session.execute(
                    t.insert(),
                    {
                        "user_id": user_id,
                        "email": email,
                        "prompt": prompt,
                        "source": source,
                        "session_id": session_id or "",
                        "created_at": _utcnow_iso(),
                        "metadata": json.dumps(metadata or {}, ensure_ascii=False, default=str),
                    },
                )
                await session.commit()
        except Exception:
            logger.warning("record_prompt failed", exc_info=True)

    async def list_prompts(
        self,
        *,
        q: str = "",
        source: Optional[str] = None,
        user_id: Optional[str] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """Paginated prompt audit trail for the admin dashboard.

        Filters are AND-combined. Text search is substring on prompt OR email.
        Dates are ISO date strings compared lexicographically against created_at.
        """
        if not await self._ensure_db():
            return {"prompts": [], "total": 0, "page": page, "page_size": page_size}
        from sqlalchemy import func, select

        t = TABLES["user_prompts"]
        stmt = select(t)
        count_stmt = select(func.count()).select_from(t)
        conditions = []

        if q:
            like_q = f"%{q}%"
            # Driver-agnostic ILIKE fallback: SQLite is case-insensitive for LIKE
            # by default for ASCII, and Postgres supports ILIKE. We use a simple
            # lower() wrapper to stay cross-dialect.
            text_condition = (
                func.lower(t.c.prompt).like(func.lower(like_q))
                | func.lower(t.c.email).like(func.lower(like_q))
            )
            conditions.append(text_condition)
        if source:
            conditions.append(t.c.source == source)
        if user_id:
            conditions.append(t.c.user_id == user_id)
        if from_date:
            conditions.append(t.c.created_at >= from_date)
        if to_date:
            # Make the upper bound inclusive of the whole day.
            conditions.append(t.c.created_at < f"{to_date}T23:59:59.999999+00:00")

        if conditions:
            where_clause = conditions[0]
            for c in conditions[1:]:
                where_clause = where_clause & c
            stmt = stmt.where(where_clause)
            count_stmt = count_stmt.where(where_clause)

        stmt = stmt.order_by(t.c.created_at.desc())
        offset = max(0, (page - 1)) * page_size
        stmt = stmt.limit(page_size).offset(offset)

        try:
            async with self._session_factory() as session:
                rows = (await session.execute(stmt)).all()
                total = (await session.execute(count_stmt)).scalar() or 0
        except Exception:
            logger.warning("list_prompts failed", exc_info=True)
            return {"prompts": [], "total": 0, "page": page, "page_size": page_size}

        def _parse_meta(raw: Any) -> dict[str, Any]:
            try:
                return json.loads(raw) if raw else {}
            except Exception:
                return {}

        return {
            "prompts": [
                UserPromptRecord(
                    id=r.id,
                    user_id=r.user_id or "",
                    email=r.email or "",
                    prompt=r.prompt or "",
                    source=r.source or "",
                    session_id=r.session_id or "",
                    created_at=r.created_at or "",
                    metadata=_parse_meta(r.metadata),
                )
                for r in rows
            ],
            "total": int(total),
            "page": page,
            "page_size": page_size,
        }

    # ------------------------------------------------------------------
    # App settings (key-value, e.g. the global daily-budget override)
    # ------------------------------------------------------------------

    async def get_setting(self, key: str) -> Optional[str]:
        """Read an app setting (None when missing or DB down)."""
        if not key or not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = TABLES["app_settings"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t.c.value).where(t.c.key == key))).first()
        return row.value if row else None

    async def set_setting(self, key: str, value: str) -> None:
        """Upsert an app setting (no-op when DB down)."""
        if not key or not await self._ensure_db():
            return None
        from sqlalchemy import select, update

        t = TABLES["app_settings"]
        async with self._session_factory() as session:
            row = (await session.execute(select(t).where(t.c.key == key))).first()
            if row is None:
                await session.execute(t.insert(), {"key": key, "value": value})
            else:
                await session.execute(update(t).where(t.c.key == key).values(value=value))
            await session.commit()
