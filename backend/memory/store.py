"""MemoryStore: tiered conversational memory (MemGPT-style).

Tiers:
  * buffer   — raw recent chat messages per session (table ``messages``)
  * semantic — long-term memories with embeddings (table ``memories``),
               including ``summary`` records produced by
               :mod:`backend.memory.summarizer`
  * preferences — per-user settings blob (table ``preferences``)

Persistence uses SQLAlchemy 2.0 async with a lazily created engine. If the
configured database is unreachable (e.g. Postgres down), the store falls
back to a local SQLite file under ``settings.data_dir``; if that also
fails, everything degrades to process-local in-memory dicts. No public
method ever raises — the answer path must survive any storage outage.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.models import ChatMessage, MemoryRecord

logger = logging.getLogger(__name__)

_RECALL_CACHE_PREFIX = "mem:recall:"
_PREFS_CACHE_PREFIX = "mem:prefs:"

#: Bound a single database operation so a wedged connection (stale pooled
#: socket, hung bootstrap) can never pin a caller forever — a chat drain
#: persisting a turn simply times out and reports the failure instead.
_DB_OP_TIMEOUT_SECONDS = 15.0
_DB_BOOTSTRAP_TIMEOUT_SECONDS = 20.0
#: Recycle pooled connections well below typical NAT/conntrack idle drops.
_POOL_RECYCLE_SECONDS = 1800


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class MemoryStore:
    """Async memory store implementing ``MemoryStoreProtocol`` (plus
    ``set_preferences`` and maintenance helpers used by pruning/summarizer).
    """

    def __init__(self, settings, cache, embedder):
        self.settings = settings
        self.cache = cache
        self.embedder = embedder
        # Lazily initialised SQLAlchemy state (heavy imports stay lazy).
        self._engine: Any = None
        self._session_factory: Any = None
        self._tables: Any = None
        self._db_ready = False
        self._db_attempted = False
        self._last_attempt = 0.0
        self._init_lock = asyncio.Lock()
        # In-memory fallback / mirror (also the last-resort store). The
        # session->owner map lets mirror reads enforce ownership: the mirror
        # is keyed by session id only, so without it a foreign session id
        # would read another user's turns on any DB-empty fallback.
        self._mem_messages: dict[str, list[ChatMessage]] = {}
        self._mem_session_users: dict[str, str] = {}
        self._mem_memories: dict[str, list[MemoryRecord]] = {}
        self._mem_prefs: dict[str, dict[str, Any]] = {}
        # Observability: hot-cache vs memory hits, plus DB failure count.
        self.stats: dict[str, int] = {"cache_hits": 0, "memory_hits": 0, "db_failures": 0}

    # ------------------------------------------------------------------
    # Engine / schema bootstrap (lazy, never raises)
    # ------------------------------------------------------------------

    def _build_schema(self):
        from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text

        metadata = MetaData()
        messages = Table(
            "messages",
            metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("session_id", String(128), index=True),
            Column("user_id", String(128), index=True),
            Column("role", String(32)),
            Column("content", Text),
            Column("created_at", String(64)),
        )
        memories = Table(
            "memories",
            metadata,
            Column("id", String(64), primary_key=True),
            Column("user_id", String(128), index=True),
            Column("session_id", String(128), default=""),
            Column("kind", String(32), default="semantic"),
            Column("content", Text),
            Column("embedding", Text),  # JSON-encoded list[float]
            Column("importance", Float, default=0.5),
            Column("created_at", String(64)),
            Column("last_accessed", String(64)),
        )
        preferences = Table(
            "preferences",
            metadata,
            Column("user_id", String(128), primary_key=True),
            Column("data", Text),  # JSON-encoded dict
        )
        return metadata, {"messages": messages, "memories": memories, "preferences": preferences}

    #: Minimum seconds between two database init attempts after a failure.
    #: A transient outage (Postgres still booting after a stack restart) must
    #: not pin the store to the in-memory fallback for the process lifetime —
    #: chat written there vanishes on the next restart. The next call past
    #: this delay retries, so the store self-heals onto durable storage.
    _RETRY_AFTER_SECONDS = 30.0

    async def _ensure_db(self) -> bool:
        """Create the engine + tables on first use. Returns True when a
        working database is available, False otherwise (in-memory mode).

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
                ready = await asyncio.wait_for(self._bootstrap(), timeout=_DB_BOOTSTRAP_TIMEOUT_SECONDS)
            except Exception:
                # Wedged connect, SQLAlchemy/aiosqlite missing or broken.
                self.stats["db_failures"] += 1
                logger.warning("memory store database init failed", exc_info=True)
                return False
            if not ready:
                self.stats["db_failures"] += 1
            return ready

    async def _bootstrap(self) -> bool:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        metadata, tables = self._build_schema()
        urls = [self.settings.database_url]
        # Strict infra mode: silently falling back to a local SQLite
        # file is forbidden — chat written there would be abandoned
        # on the next boot ("my history disappeared"). The in-memory
        # mode takes over and the outage is reported via /ready.
        if not self.settings.strict_infra_enabled:
            try:
                data_dir = self.settings.ensure_data_dir()
                fallback = f"sqlite+aiosqlite:///{(data_dir / 'memory_fallback.db').as_posix()}"
                if fallback not in urls:
                    urls.append(fallback)
            except Exception:
                pass
        for url in urls:
            engine = None
            try:
                engine = create_async_engine(
                    url,
                    # Drop connections that went stale while idle (docker/NAT
                    # conntrack drops them silently): without a pre-ping, the
                    # first query on a dead socket hangs in TCP retransmission
                    # for minutes — wedging whichever coroutine holds it.
                    pool_pre_ping=True,
                    pool_recycle=_POOL_RECYCLE_SECONDS,
                )
                async with engine.begin() as conn:
                    await conn.run_sync(metadata.create_all)
                self._engine = engine
                self._session_factory = async_sessionmaker(engine, expire_on_commit=False)
                self._tables = tables
                self._db_ready = True
                return True
            except Exception:
                if engine is not None:
                    try:
                        await engine.dispose()
                    except Exception:
                        pass
        return False

    # ------------------------------------------------------------------
    # Buffer (short-term conversation window)
    # ------------------------------------------------------------------

    async def load_buffer(self, session_id: str, limit: int = 20) -> list[ChatMessage]:
        """Return the most recent ``limit`` messages of a session, oldest first."""
        try:
            if await self._ensure_db():
                from sqlalchemy import select

                t = self._tables["messages"]
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(t).where(t.c.session_id == session_id).order_by(t.c.id.desc()).limit(limit)
                        )
                    ).all()
                return [
                    ChatMessage(
                        role=r.role,
                        content=r.content,
                        created_at=datetime.fromisoformat(r.created_at),
                    )
                    for r in reversed(rows)
                ]
        except Exception:
            self.stats["db_failures"] += 1
        return list(self._mem_messages.get(session_id, []))[-limit:]

    async def append_turn(self, session_id: str, user_id: str, messages: list[ChatMessage]) -> bool:
        """Append a conversation turn to the buffer (in-memory mirror + DB).

        Returns True when the turn landed in the database. On any DB failure
        the turn survives in the in-memory mirror and False is returned so
        the caller can retry — a silently lost turn made recovered chat runs
        vanish without a trace. The mirror extend is idempotent: a retry with
        the same message objects does not duplicate the mirrored turn.
        """
        mirror = self._mem_messages.setdefault(session_id, [])
        if messages and mirror[-len(messages) :] != messages:
            mirror.extend(messages)
        self._mem_session_users.setdefault(session_id, user_id)
        try:
            return await asyncio.wait_for(
                self._append_turn_db(session_id, user_id, messages),
                timeout=_DB_OP_TIMEOUT_SECONDS,
            )
        except Exception:
            self.stats["db_failures"] += 1
            logger.warning(
                "memory append_turn failed; turn kept in the in-memory mirror",
                exc_info=True,
            )
            return False

    async def _append_turn_db(self, session_id: str, user_id: str, messages: list[ChatMessage]) -> bool:
        if not await self._ensure_db():
            return False
        t = self._tables["messages"]
        async with self._session_factory() as session:
            await session.execute(
                t.insert(),
                [
                    {
                        "session_id": session_id,
                        "user_id": user_id,
                        "role": m.role,
                        "content": m.content,
                        "created_at": _iso(m.created_at),
                    }
                    for m in messages
                ],
            )
            await session.commit()
        return True

    # ------------------------------------------------------------------
    # History (per-user session listing for the chat history API)
    # ------------------------------------------------------------------

    async def list_sessions(self, user_id: str) -> list[dict[str, Any]]:
        """List the user's chat sessions, most recently updated first.

        Each entry: session_id, title (first user message, ~80 chars),
        created_at, updated_at, message_count. Empty list when the DB is
        unavailable — history must never break the chat path.
        """
        try:
            if await self._ensure_db():
                from sqlalchemy import select

                t = self._tables["messages"]
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(t).where(t.c.user_id == user_id).order_by(t.c.id)
                        )
                    ).all()
                sessions: dict[str, dict[str, Any]] = {}
                first_user_msg: dict[str, str] = {}
                for r in rows:
                    entry = sessions.setdefault(
                        r.session_id,
                        {
                            "session_id": r.session_id,
                            "title": "",
                            "created_at": r.created_at,
                            "updated_at": r.created_at,
                            "message_count": 0,
                        },
                    )
                    entry["message_count"] += 1
                    entry["updated_at"] = r.created_at
                    if r.role == "user" and r.session_id not in first_user_msg:
                        first_user_msg[r.session_id] = (r.content or "").strip()
                for session_id, entry in sessions.items():
                    entry["title"] = first_user_msg.get(session_id, "")[:80]
                return sorted(sessions.values(), key=lambda e: e["updated_at"], reverse=True)
        except Exception:
            self.stats["db_failures"] += 1
        return []

    async def session_owner(self, session_id: str) -> Optional[str]:
        """Best-effort owner of a session (mirror first, then the DB).

        None when the session is unknown everywhere — callers treat that as
        "new session the current user may claim", never as cross-user access.
        """
        owner = self._mem_session_users.get(session_id)
        if owner is not None:
            return owner
        try:
            if await self._ensure_db():
                from sqlalchemy import select

                t = self._tables["messages"]
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(t.c.user_id).where(t.c.session_id == session_id).limit(1)
                        )
                    ).first()
                return str(row[0]) if row else None
        except Exception:
            self.stats["db_failures"] += 1
        return None

    def _mirror_session_messages(self, user_id: str, session_id: str) -> list[ChatMessage]:
        """Mirror read that enforces ownership (the mirror is keyed by
        session id only, so this check is the whole access control)."""
        if self._mem_session_users.get(session_id) != user_id:
            return []
        return list(self._mem_messages.get(session_id, []))

    async def get_session_messages(self, user_id: str, session_id: str) -> list[ChatMessage]:
        """Return one session's messages, oldest first, scoped to `user_id`.

        Empty list when the session doesn't exist or belongs to another user
        (the API maps this to 404). When the database is unavailable — or
        lacks a turn that only reached the in-memory mirror (a drained chat
        run whose DB write failed) — falls back to the mirror, which is keyed
        by session id only: the mirror fallback is therefore gated on the
        recorded session owner, so a foreign session id NEVER serves another
        user's turns, in any mode.
        """
        try:
            messages = await asyncio.wait_for(
                self._get_session_messages_db(user_id, session_id),
                timeout=_DB_OP_TIMEOUT_SECONDS,
            )
            if messages:
                return messages
        except Exception:
            self.stats["db_failures"] += 1
            logger.warning(
                "memory get_session_messages failed; using the in-memory mirror",
                exc_info=True,
            )
        return self._mirror_session_messages(user_id, session_id)

    async def _get_session_messages_db(self, user_id: str, session_id: str) -> list[ChatMessage]:
        if not await self._ensure_db():
            return []
        from sqlalchemy import select

        t = self._tables["messages"]
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(t)
                    .where(t.c.user_id == user_id)
                    .where(t.c.session_id == session_id)
                    .order_by(t.c.id)
                )
            ).all()
        return [
            ChatMessage(
                role=r.role,
                content=r.content,
                created_at=datetime.fromisoformat(r.created_at),
            )
            for r in rows
        ]

    async def delete_session(self, user_id: str, session_id: str) -> int:
        """Delete one session's messages, scoped to its owner. Rows deleted.

        The in-memory mirror is keyed by session_id only and cannot enforce
        ownership, so it is used solely when the DB is unavailable (degraded
        dev mode); with a live DB the scoped delete is authoritative.
        """
        db_ok = False
        try:
            db_ok = await self._ensure_db()
            if db_ok:
                from sqlalchemy import delete

                t = self._tables["messages"]
                async with self._session_factory() as session:
                    result = await session.execute(
                        delete(t)
                        .where(t.c.user_id == user_id)
                        .where(t.c.session_id == session_id)
                    )
                    await session.commit()
                    return result.rowcount or 0
        except Exception:
            self.stats["db_failures"] += 1
        if (
            not db_ok
            and session_id in self._mem_messages
            and self._mem_session_users.get(session_id) == user_id
        ):
            deleted = len(self._mem_messages[session_id])
            del self._mem_messages[session_id]
            self._mem_session_users.pop(session_id, None)
            return deleted
        return 0

    # ------------------------------------------------------------------
    # Semantic long-term memory
    # ------------------------------------------------------------------

    async def _load_records(self, user_id: Optional[str] = None) -> Optional[list[MemoryRecord]]:
        """Load memory rows from the DB. Returns None when DB unavailable."""
        if not await self._ensure_db():
            return None
        from sqlalchemy import select

        t = self._tables["memories"]
        async with self._session_factory() as session:
            stmt = select(t)
            if user_id is not None:
                stmt = stmt.where(t.c.user_id == user_id)
            rows = (await session.execute(stmt)).all()
        records = []
        for r in rows:
            try:
                embedding = json.loads(r.embedding) if r.embedding else None
            except Exception:
                embedding = None
            records.append(
                MemoryRecord(
                    id=r.id,
                    user_id=r.user_id,
                    session_id=r.session_id or "",
                    kind=r.kind or "semantic",
                    content=r.content or "",
                    embedding=embedding,
                    importance=r.importance if r.importance is not None else 0.5,
                    created_at=datetime.fromisoformat(r.created_at),
                    last_accessed=datetime.fromisoformat(r.last_accessed),
                )
            )
        return records

    async def recall(self, user_id: str, query: str, limit: int = 5) -> list[MemoryRecord]:
        """Embed ``query`` and cosine-rank the user's stored memories.

        Hot results are served from the cache; ``stats`` counts cache hits
        versus actual memory (re)computations.
        """
        cache_key = _RECALL_CACHE_PREFIX + hashlib.sha256(f"{user_id}|{query}".encode()).hexdigest()[:32]
        try:
            cached = await self.cache.get(cache_key)
        except Exception:
            cached = None
        if cached:
            self.stats["cache_hits"] += 1
            try:
                return [MemoryRecord(**d) for d in cached]
            except Exception:
                pass  # corrupt cache entry: recompute below

        try:
            records = await self._load_records(user_id)
        except Exception:
            self.stats["db_failures"] += 1
            records = None
        if records is None:
            records = list(self._mem_memories.get(user_id, []))

        query_vec: Optional[list[float]] = None
        if query:
            try:
                query_vec = (await self.embedder.embed([query]))[0]
            except Exception:
                query_vec = None

        scored = [
            (_cosine(query_vec, r.embedding) if query_vec and r.embedding else 0.0, r.importance, r)
            for r in records
        ]
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        out = [r for _, _, r in scored[:limit]]
        now = _utcnow()
        for r in out:
            r.last_accessed = now
        self.stats["memory_hits"] += len(out)
        try:
            await self.cache.set(cache_key, [r.model_dump(mode="json") for r in out])
        except Exception:
            pass
        return out

    async def remember(self, record: MemoryRecord) -> None:
        """Persist a memory record (embedding it first if needed)."""
        if record.embedding is None and record.content:
            try:
                record.embedding = (await self.embedder.embed([record.content]))[0]
            except Exception:
                record.embedding = None
        # In-memory mirror (upsert by id).
        bucket = self._mem_memories.setdefault(record.user_id, [])
        bucket[:] = [r for r in bucket if r.id != record.id]
        bucket.append(record)
        try:
            if await self._ensure_db():
                from sqlalchemy import delete

                t = self._tables["memories"]
                async with self._session_factory() as session:
                    await session.execute(delete(t).where(t.c.id == record.id))
                    await session.execute(
                        t.insert(),
                        {
                            "id": record.id,
                            "user_id": record.user_id,
                            "session_id": record.session_id,
                            "kind": record.kind,
                            "content": record.content,
                            "embedding": json.dumps(record.embedding) if record.embedding else None,
                            "importance": record.importance,
                            "created_at": _iso(record.created_at),
                            "last_accessed": _iso(record.last_accessed),
                        },
                    )
                    await session.commit()
                await self._invalidate_recall_cache()
        except Exception:
            self.stats["db_failures"] += 1

    async def _invalidate_recall_cache(self) -> None:
        try:
            await self.cache.clear_prefix(_RECALL_CACHE_PREFIX)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Preferences
    # ------------------------------------------------------------------

    async def get_preferences(self, user_id: str) -> dict[str, Any]:
        """Return the user's preference blob ({} when none stored)."""
        cache_key = _PREFS_CACHE_PREFIX + user_id
        try:
            cached = await self.cache.get(cache_key)
            if isinstance(cached, dict):
                return cached
        except Exception:
            pass
        try:
            if await self._ensure_db():
                from sqlalchemy import select

                t = self._tables["preferences"]
                async with self._session_factory() as session:
                    row = (await session.execute(select(t).where(t.c.user_id == user_id))).first()
                data = json.loads(row.data) if row and row.data else {}
                try:
                    await self.cache.set(cache_key, data)
                except Exception:
                    pass
                return data
        except Exception:
            self.stats["db_failures"] += 1
        return dict(self._mem_prefs.get(user_id, {}))

    async def set_preferences(self, user_id: str, prefs: dict[str, Any]) -> None:
        """Merge ``prefs`` into the user's stored preference blob (top-level keys)."""
        current = await self.get_preferences(user_id)
        merged = {**dict(current or {}), **dict(prefs)}
        self._mem_prefs[user_id] = dict(merged)
        try:
            if await self._ensure_db():
                from sqlalchemy import delete

                t = self._tables["preferences"]
                async with self._session_factory() as session:
                    await session.execute(delete(t).where(t.c.user_id == user_id))
                    await session.execute(t.insert(), {"user_id": user_id, "data": json.dumps(merged, default=str)})
                    await session.commit()
        except Exception:
            self.stats["db_failures"] += 1
        try:
            await self.cache.set(_PREFS_CACHE_PREFIX + user_id, dict(merged))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Maintenance helpers (used by pruning.py / summarizer.py)
    # ------------------------------------------------------------------

    async def list_memories(self, user_id: Optional[str] = None) -> list[MemoryRecord]:
        """List stored memory records, optionally restricted to one user."""
        try:
            records = await self._load_records(user_id)
        except Exception:
            self.stats["db_failures"] += 1
            records = None
        if records is not None:
            return records
        if user_id is not None:
            return list(self._mem_memories.get(user_id, []))
        return [r for bucket in self._mem_memories.values() for r in bucket]

    async def delete_memories(self, record_ids: list[str]) -> int:
        """Delete records by id. Returns how many were removed."""
        if not record_ids:
            return 0
        ids = set(record_ids)
        removed = 0
        for uid, bucket in self._mem_memories.items():
            before = len(bucket)
            bucket[:] = [r for r in bucket if r.id not in ids]
            removed += before - len(bucket)
        try:
            if await self._ensure_db():
                from sqlalchemy import delete, func, select

                t = self._tables["memories"]
                async with self._session_factory() as session:
                    count = (
                        await session.execute(select(func.count()).select_from(t).where(t.c.id.in_(record_ids)))
                    ).scalar() or 0
                    await session.execute(delete(t).where(t.c.id.in_(record_ids)))
                    await session.commit()
                removed = max(removed, int(count))
                await self._invalidate_recall_cache()
        except Exception:
            self.stats["db_failures"] += 1
        return removed
