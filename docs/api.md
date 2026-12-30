# API Reference

Base URL: `http://localhost:8000`. App: `backend.api.main:app`
(`create_app()`). All `/api/v1/*` endpoints require
`Authorization: Bearer <jwt>` (minimum role `viewer` for chat/search;
document ingestion requires higher privileges — see
[security.md](security.md)).

## Auth (`backend/api/routers/auth.py`)

Two account sources, checked in order: the database user store (accounts
created via `POST /auth/register`) and the in-memory dev store (in
`development` an `admin` / `admin123` user is created at boot; extra users
can be injected via the `LEGAL_AI_DEV_USERS` env var —
`user1:pass1:role,user2:pass2:role`, role ∈ `admin|legal_expert|user|viewer`).

### POST /api/v1/auth/register

```json
{ "email": "awa@example.com", "password": "motdepasse1", "name": "Awa" }
```

`email` OR `phone` (E.164) is required; both may be given. → `201` + the
same token payload as `/auth/token` (auto-login).

### POST /api/v1/auth/token

```json
{ "username": "admin", "password": "admin123" }
```

→ `200`

```json
{ "access_token": "<jwt>", "token_type": "bearer", "expires_in": 3600, "role": "admin" }
```

Tokens are HS256 JWTs (`sub`, `role`, `exp`), lifetime
`LEGAL_AI_JWT_EXPIRE_MINUTES` (default 60). `username` accepts an email, a
phone number, or a dev-store username.

### POST /api/v1/auth/refresh

Exchanges a valid Bearer token for a fresh one (sliding renewal, same
session `jti`). Expired or displaced tokens get a 401.

### POST /api/v1/auth/logout → `204`

Revokes the caller's active session **for the current device class** (see
`X-Device-Id` below); the old token 401s on next use. Clients should also
discard the token locally.

### DELETE /api/v1/auth/me → `204`

Permanently deletes the caller's account: user row, personal workspace,
usage and prompt rows, plus best-effort purge of chat history and long-term
memory. All sessions (all device classes) are revoked. Dev-store accounts
get `400`; the last admin account gets `403`.

### POST /api/v1/auth/password-reset/request → `202` (always)

```json
{ "identifier": "awa@example.com" }
```

Starts a password reset (email OR phone as identifier). The response is
always `202` so accounts cannot be enumerated. When the account has an
email and SMTP is configured (`LEGAL_AI_SMTP_*`), a reset link
(`{LEGAL_AI_FRONTEND_URL}/reinitialiser?token=…`, 30-min validity) is
emailed; in development without SMTP the link is logged. Phone-only
accounts have no delivery channel yet.

### POST /api/v1/auth/password-reset/confirm

```json
{ "token": "<from-email>", "new_password": "nouveaumdp2" }
```

→ `200` `{"detail": "password updated"}`; `400` on invalid/expired token.
All existing sessions are revoked — every device must log in again.

### GET /api/v1/auth/me/preferences → `{ "preferences": {…} }`

The current user's stored preferences (persona, display choices) from the
memory store. Registered accounts only.

### PUT /api/v1/auth/me/preferences

```json
{ "preferences": { "persona": "etudiant" } }
```

→ merged preferences. Registered accounts only.

### GET /api/v1/auth/me/memories → `{ "memories": [{id, kind, content, created_at, last_accessed}] }`

Transparency view: what the assistant remembers about the current user (max 50).

### DELETE /api/v1/auth/me/memories → `204` — erase all of the current user's memories.

### DELETE /api/v1/auth/me/memories/{memory_id} → `204` — erase one specific memory of the current user (owner-checked, `404` if unknown/foreign).

### Native clients: `X-Device-Id` header

Native apps (iOS/Android) MUST send `X-Device-Id: <stable-uuid>` on every
request (login included). Its presence (a) fingerprints the session on the
device UUID instead of `user-agent|accept-language|IP` — mobile networks
change IPs mid-session (CGNAT, Wi-Fi↔cellular), and (b) scopes the
single-active-session slot per device class (`active_session:{user}:mobile`
vs. the unscoped web key), so a phone and a browser stay logged in
simultaneously while two phones still kick each other out.

## Chat (`backend/api/routers/chat.py`)

### POST /api/v1/chat

Runs the full agentic workflow for one query (`ChatRequest`):

```json
{
  "query": "Quels sont les droits d'un salarié licencié au Burkina Faso ?",
  "session_id": null,
  "language": "fr",
  "scenario_date": "2026-07-01",
  "folder_id": null
}
```

→ `ChatResponse` (abridged):

```json
{
  "session_id": "a1b2c3…",
  "answer": {
    "answer": "Selon le Code du travail … [1]",
    "citations": [{ "label": "Code du travail, art. 39", "verified": true }],
    "confidence": 0.82,
    "language": "fr",
    "warnings": [],
    "conflicts": [],
    "requires_human_review": false,
    "refused": false
  },
  "trace": ["input_guardrail: allowed", "planner: 3 search tasks (heuristic planner)", "…"],
  "latency_ms": 1342.5
}
```

**Trace gating (spec §48)**: the internal chain-of-thought is exposed to
ADMIN tokens only. Non-admin roles receive `"trace": []` here, trace-free
`update` frames on SSE, and a trace-free final object on the WebSocket. The
shared answer cache never stores the trace, so a cached replay cannot leak it
either. Cache entries are keyed by a full context fingerprint (user scope,
language, scenario date, role models, embeddings, corpus generation, prompts,
and generation settings), so temporal, language, and personalized answers do
not cross-contaminate.

**Case-linked chat (`folder_id`) and `metadata.legal_reasoning`**: passing an
owner-scoped `folder_id` (also accepted by `/chat/stream?folder_id=` and WS
payloads) loads that folder's persistent case memory and folder documents as
case-fact evidence (`UPLOADED_DOCUMENT` authority, never legal authority),
bypasses the shared answer cache, and absorbs user-stated case facts into the
case memory as `status="allegue"`, `origin="chat"`. Foreign folders return
`404`. Every retrieval answer (including fast-lane ones) also carries
`answer.metadata["legal_reasoning"]` (a `LegalReasoningChain` JSON: issues,
`rule_indices` into `answer.evidence`, subsumption, counter-arguments,
qualitative risk, hierarchy notes, gaps and next steps) and `case_id` when a
folder is linked. User-stated personal facts are additionally persisted to
long-term semantic memory (`backend/memory/personal_facts.py`, quote-verified
against the user's own wording).

### GET /api/v1/chat/stream (SSE)

Query parameters: `query` (required), `session_id`, `language`, `scenario_date`,
`folder_id`.
The legacy `model` parameter is accepted for compatibility but ignored; users
cannot select a chat model. Emits one `data:` frame per pipeline node
(including one per parallel
`retrieval_branch`), then a final frame with the whole `ChatResponse`:

```
data: {"type": "node_start", "node": "planner"}

data: {"type": "update", "node": "planner", "update": {…}}

data: {"type": "update", "node": "retrieval_branch", "update": {…}}

data: {"type": "delta", "text": "La création d'une SARL "}

data: {"type": "delta", "text": "est régie par l'AUSCGIE…"}

data: {"type": "final", "response": {"session_id": "…", "answer": {…}, "latency_ms": …}}
```

`node_start` fires when a node BEGINS (real-time "running" indicator);
`update` fires when it completes. Idle periods are kept alive with `: hb`
heartbeat comment frames (every `LEGAL_AI_CHAT_HEARTBEAT_SECONDS`, 10s by
default). A per-run watchdog enforces `LEGAL_AI_CHAT_RUN_TIMEOUT_SECONDS`
(280s by default, 600s in the Mac Mini deployment) and emits an error frame
instead of hanging forever.

Run metadata and cancellation signals are shared through the cache, so
`POST /chat/cancel` works even when it reaches a different API worker than the
one executing the graph. Each run has a unique ID to prevent an old Stop
request from cancelling a newer question in the same conversation.

`delta` frames carry chunks of the **final, verified** answer text (after
claim/citation verification and the output guardrail — nothing unverified is
ever streamed): they precede the `final` frame, concatenate exactly to
`response.answer.answer`, and play back over ~2 s (word-boundary chunks).
The `final` frame remains the authoritative payload (citations, confidence,
metadata); clients that ignore `delta` behave exactly as before. The
WebSocket endpoint (`/ws/chat`) emits the same `delta` → `final` sequence.

Failures surface as `{"type": "error", "detail": "…"}` frames; a user stop
surfaces as `{"type": "cancelled"}`. Responses carry `Cache-Control: no-cache`
and `X-Accel-Buffering: no`.

If the client disconnects mid-run (mobile screen lock, network drop), the
server keeps the run alive, persists the completed turn in the session
history, and pushes a "Réponse prête" notification to the user's devices
(see Push). Clients recover the answer by polling
`GET /chat/sessions/{session_id}` on resume.

### POST /api/v1/chat/cancel

Stops an in-flight run: body `{"session_id": "…"}`. Cancelling raises
`CancelledError` inside the LangGraph execution, so the workflow (including
parallel retrieval branches and in-flight LLM calls) really stops in the
backend. Returns `{"cancelled": true|false}` (`false` when no run is active
for that session). Aborted runs persist nothing and are not metered.

### WS /api/v1/ws/chat

WebSocket equivalent: send a `ChatRequest` JSON, receive the same per-node
update objects, then the final `ChatResponse`.

## Documents (`backend/api/routers/documents.py`)

### POST /api/v1/documents

Multipart upload (PDF, DOCX, HTML, MD, …) — ingests and indexes the file.
→ `DocumentIngestResult`:

```json
{ "document_id": "…", "document_name": "code-du-travail.pdf",
  "chunks_created": 412, "version": 2, "status": "indexed" }
```

`status` is `indexed`, `failed` or `skipped_duplicate` (content hash match).

### GET /api/v1/documents/{document_id}

Version/status info for one document, combining the version store
(`versions.json` — version, content hash, article count) with the document's
chunks in the vector store (name, chunk count); the latest persisted ingestion
record (`ingestion_results.json`) is included under `ingestion` when present.
`404` when the document is unknown to both stores.

```json
{ "document_id": "…", "document_name": "code-du-travail.pdf", "version": 2,
  "content_hash": "…", "article_count": 412, "chunk_count": 830,
  "ingestion": { "status": "indexed", "timestamp": "…" } }
```

## Citations (`backend/api/routers/citations.py`)

### GET /api/v1/citations/{chunk_id}

Resolves a citation/chunk id to its evidence record — a direct primary-key
lookup in the vector store (`get_by_ids`), no similarity search, no LLM.
Returns a `CitationRecord` (metadata subset of `EvidenceChunk`: document
name/id, article, section, dates, url, content…). `404` when the chunk id is
unknown, `503` when the vector store is unavailable.

## Sources (`backend/api/routers/sources.py`)

### GET /api/v1/sources

Corpus browser listing: every indexed document (`SourceListItem[]`) with
`document_id`, `document_name`, `version`, `chunk_count`, `folder`
(bf/ohada/uemoa/cima), `status`, `authority`, `document_type`, `law_number`,
`publication_date`, `legal_domains`. Built from the ingestion journal +
version store + metadata manifest — no vector-store queries, cheap to poll.

### GET /api/v1/sources/{document_id}/articles

Article index of one document: `{article, section, page, preview}[]` (sorted
numerically when possible; preview = first ~120 chars, parent chunks
preferred). `404` when the document is unknown, `503` when the vector store
is unavailable.

### GET /api/v1/sources/{document_id}

Document-level source record (`SourceRecord`): version, content hash and
article count from the version store, plus document metadata (name, authority,
`document_type`, `law_number`, status, publication/effective dates, url,
language) taken from the document's chunks. `chunk_count` is always included.
A document is "known" when the version store tracks it or the vector store
still holds one of its chunks — otherwise `404`.

## Freshness (`backend/api/routers/freshness.py`)

### GET /api/v1/freshness/events?limit=50

The "Nouveautés" feed: detected changes on monitored official sources (new
laws, updated pages), newest first — `{source_name, url, kind, detected_at,
detail, metadata}[]`. Written by the lifespan polling loop when
`LEGAL_AI_FRESHNESS_CHECK_ENABLED=true` (store: `data/freshness_events.jsonl`,
capped at 500 events).

## Bookmarks (`backend/api/routers/bookmarks.py`)

Saved answer snapshots; they survive chat-history deletion. All endpoints
require a registered account (dev-store/anonymous → 400/401).

### POST /api/v1/bookmarks

```json
{ "query": "Préavis ?", "answer": "Un mois [1].", "confidence": 0.9, "session_id": "…" }
```

→ `201` `{id, query, answer, confidence, session_id, created_at}`.

### GET /api/v1/bookmarks → the current user's bookmarks (newest first).

### DELETE /api/v1/bookmarks/{bookmark_id} → `204` (owner-scoped; `404` when foreign/unknown).

## Dossiers (`backend/api/routers/dossiers.py`)

Personal documents ("Mes dossiers") uploaded for AI analysis — unlike
`POST /documents` (expert corpus ingestion), these are per-user and never
enter the shared corpus. Files and extracted text live on disk under
`data/user_dossiers/<user_id>/<dossier_id>/`; the `user_dossiers` table is
the index. All endpoints require a registered account and are owner-scoped
(`404` when foreign/unknown).

### POST /api/v1/dossiers

Multipart `file` (PDF/TXT/MD/DOCX, capped by `max_upload_bytes_user`) +
optional `title`. Extracts the text immediately (scanned/image-only files
yield `status="error"` with a French message).

→ `201` `{id, name, original_name, extension, size_bytes, char_count, page_count, status, error, created_at}`.
`415` for unsupported extensions, `413` when over the size cap.

### GET /api/v1/dossiers → the current user's dossiers (newest first).

### GET /api/v1/dossiers/{dossier_id}/text → `{dossier, text}` (extracted text).

### DELETE /api/v1/dossiers/{dossier_id} → `204` (row + files on disk).

### POST /api/v1/dossiers/{dossier_id}/analyze

```json
{ "question": "Quel est le montant du loyer ?" }
```

One LLM call grounded exclusively on the extracted text (first ~32 000
chars; longer documents come back flagged). Enforces the daily budget like
chat and meters token usage.

→ `{answer, truncated, chars_used}`. `422` when the dossier has no usable text.

### Async analysis jobs (used by the web app)

Analyses routinely take several minutes — beyond the 100 s proxy timeout of
the Cloudflare tunnel, where a blocking POST gets a 524 while the backend
keeps working. Both analyze endpoints (dossier and folder) therefore have a
job variant; the folder variant additionally takes `mode: "case" | "documents"`.

```
POST /api/v1/dossiers/{dossier_id}/analyze/jobs          → 202 {job_id}
GET  /api/v1/dossiers/{dossier_id}/analyze/jobs/{job_id} → {status, result?, error?}
POST /api/v1/dossiers/folders/{folder_id}/analyze/jobs          → 202 {job_id}
GET  /api/v1/dossiers/folders/{folder_id}/analyze/jobs/{job_id} → {status, result?, error?}
```

`status` is `running` → `done` (with `result` = the synchronous endpoint's
payload) or `failed` (with a French user-facing `error`). Jobs live in the
shared cache (1 h TTL), are owner-scoped (`404` for anyone else), and are
lost if the API restarts mid-run — the client then sees `404` and should
retry. The blocking endpoints remain for the mobile app.

## Case prep & mémoire d'affaire (`backend/api/routers/case_prep.py`)

All folder routes below are under `/api/v1/dossiers/folders/{folder_id}` and
require a registered account and folder ownership (`404` when foreign/unknown).
Slow LLM endpoints also expose a `/jobs` variant returning `202 {job_id}`;
poll them with the existing `GET .../analyze/jobs/{job_id}` route (same owner
scoped cache namespace).

| Method & path | Purpose |
|---|---|
| `GET .../memory` | Persistent `CaseMemory` (auto-builds deterministic verbatim-grounded memory if stale). |
| `POST .../memory/refresh?enrich=true` | Full quote-verified rebuild from folder documents (LLM enrichment when non-mock; items whose `source_quote` is not in a document are dropped and counted in `extraction_stats.dropped_ungrounded`). Supports `/memory/refresh/jobs`. |
| `PATCH .../memory` | Update user-owned `perspective`, `strategy_notes`, `open_questions` (never wiped by auto-refresh). |
| `POST .../memory/items` | Add a manual `fact`, `chronology` event, `deadline` (`due_date` or deterministic `start_date`+`duration_value`+`duration_unit`), `issue` or `party`. A supplied `source_quote` must verify verbatim against `source_doc_id` (`422` otherwise). |
| `DELETE .../memory/items/{kind}/{item_id}` | Remove one item; deleted auto/LLM items stay suppressed on later refreshes. |
| `POST .../strategy` (and `/jobs`) | Adversarial argument tree per legal issue (`our_arguments`, `opposing_arguments`, `rebuttals`, qualitative `risk_level`, `risk_factors`, `missing_evidence`, branch `authorities`). `evidence_indices` on arguments index `branch.authorities` (1-based). Claims are graded with `verify_claims`; contradictory proposals for our side are dropped. |
| `POST .../evidence-matrix` | Deterministic evidence matrix: per fact-to-prove, verbatim supporting/contradicting sentences from folder docs, strength and gap note. |
| `POST .../hearing-kit` (and `/jobs`) | Plain-language printable `HearingKit` (key points, pieces checklist, expected attacks & calm answers, judge questions, conduct rules, glossary, authorities). |
| `POST .../triage` (and `/jobs`) | Document triage (`dossier_id` or pasted `text`): plain-language meaning, obligations, deadlines with deterministic dates and verbatim quotes, legally verified risks if ignored, action plan. |
| `POST .../simulation/start` | Start a hearing simulation (`role: "juge" | "partie_adverse"`), returns `session_id` + first question. |
| `POST .../simulation/turn` | Submit user's `answer` for `session_id` (owner-checked against `user_id` and `folder_id`) → `feedback_on_previous` (coherence, risks, quote-verified `fact_conflicts`, `stronger_phrasing`) + next question. |
| `POST .../cite-check` | Same as `/legal-intel/cite-check` scoped under folder ownership. |

## Legal intelligence global (`backend/api/routers/case_prep.py`, `/api/v1/legal-intel`)

`VIEWER` role (registered account required for `triage` metering); deterministic
endpoints run with zero LLM calls.

| Method & path | Body | Purpose |
|---|---|---|
| `POST /api/v1/legal-intel/cite-check` | `{text, scenario_date?}` | Extracts article/law/decision citations and nearby « … » quotes; resolves them against retriever + legal knowledge graph; checks lifecycle status, incoming `repeals`/`amends` edges, quote fidelity (`verify_quote`), ambiguity and explicit French-law jurisdiction (`hors_juridiction`). Returns `CiteCheckReport` (`green`/`amber`/`red` signals). Absence from the corpus is `amber` (corpus gap ≠ non-existence); an article absent from an instrument that IS indexed is `red`. |
| `POST /api/v1/legal-intel/citator` | `{reference, article?}` | `AuthorityTreatmentReport`: status, abrogating/amending instruments, related versions, cross-referencing provisions and related case law. |
| `POST /api/v1/legal-intel/triage` | `{text, doc_name?}` | Standalone document triage without creating a folder. |
| `POST /api/v1/legal-intel/deadlines/calculate` | `{start_date, duration, unit: "days"\|"weeks"\|"months"}` | Pure calendar computation (`compute_deadline`). |
| `GET /api/v1/legal-intel/perspectives` | — | Map of allowed `perspective` keys to French labels. |

## Share (`backend/api/routers/share.py`)

### POST /api/v1/share

```json
{ "query": "…", "answer": "…", "citations": [{ "label": "…", "verified": true }], "confidence": 0.9 }
```

→ `201` `{token, url_path}` where `url_path` is `/partage/<token>` on the web
app. Snapshots outlive history deletion but die with the author's account.

### GET /api/v1/share/{token}

**PUBLIC** (no auth): `{query, answer, citations[], confidence, created_at}`.
`404` when the token is unknown.

## Push (`backend/api/routers/push.py`)

Device tokens for two alert kinds, delivered via the Expo Push API
(`LEGAL_AI_PUSH_NOTIFICATIONS_ENABLED=true`, sender: `backend/core/push.py`;
dead tokens pruned on DeviceNotRegistered):

- "Nouveautés juridiques" broadcasts to every registered device when the
  freshness loop detects a change;
- "Réponse prête" (`data: {kind: "chat_answer", session_id}`) to the asking
  user's devices only, when a chat run completes after the client
  disconnected (locked phone, app killed). The answer text never appears in
  the notification; the app loads it from the session history on tap.

### POST /api/v1/push/token

```json
{ "token": "ExponentPushToken[…]", "device_id": "<X-Device-Id value>" }
```

→ `200` (idempotent upsert; rebinds the token to the current user).
`422` when the token isn't an Expo push token. Registered accounts only.

### DELETE /api/v1/push/token `{ "token": "…" }` → `204` (owner-scoped, call it on logout).

## Mobile (`backend/api/routers/mobile.py`)

### GET /api/v1/app/version

Public (no auth — the apps call it before login). Returns the latest store
release so the mobile apps can prompt for an update at launch and show an
update button on the account screen:

```json
{ "latest_version": "1.0.4", "release_notes": "…",
  "store_url_ios": "https://apps.apple.com/app/id6826883491",
  "store_url_android": "https://play.google.com/store/apps/details?id=net.neobytech.yawoto" }
```

Backed by `data/mobile_release.json` — bump `latest_version` / `release_notes`
there when a store release goes live; the store URLs are defaults the file can
override. A missing or corrupt file returns an empty `latest_version`, which
the apps treat as "no update info" (no prompt).

## Models and usage (`backend/api/routers/models.py`, `usage.py`)

`GET /api/v1/models` is a read-only compatibility/status endpoint for the
fixed Afrikia role models: `afrikia/gemma4-e4b`, `afrikia/qwen2.5-7b` and
`afrikia/nemotron-3-nano`. Its response includes `"selectable": false`. Users cannot
select models, and legacy `model` request fields or query parameters are
ignored; the server always applies its fixed role assignments.

`GET /api/v1/usage/me` returns today's usage, 30-day history, and the shared
budgets: `daily_token_budget` (also exposed as `daily_budget` for compatibility)
and `remaining_tokens`, plus the AI-credit state. The daily token budget is a
shared 5 000 000-token anti-abuse backstop; the real usage cap is the monthly
AI-credit allotment of the subscription tier — there is no daily request-count
limit. Anti-abuse rate limits remain active regardless of the fixed model
assignments.

## Admin (`backend/api/routers/admin.py`)

All endpoints require the ADMIN role.

### User lifecycle

`GET /api/v1/admin/users` lists accounts with `is_active`, roles and daily usage.
`PATCH /api/v1/admin/users/{id}` changes a role. `POST
/api/v1/admin/users/{id}/suspend` suspends an account and revokes its sessions;
`POST /api/v1/admin/users/{id}/reactivate` restores access. `DELETE
/api/v1/admin/users/{id}` permanently removes the account and associated data.
Self suspend/delete and removing the last active admin return `400`; unknown
accounts return `404`.

### GET /api/v1/admin/audit-log?limit=100

Most recent entries of the in-memory audit ring buffer (newest first), filled
by the audit middleware. `limit` ∈ 1–1000. Response: `{entries, count, cap}`
where `cap` is the buffer capacity.

### GET /api/v1/admin/ingestion/status

Per-document ingestion state: `documents` (version, content hash, article
count per document from `versions.json`), `total_documents`,
`store_updated_at`, and `failed_documents` — the real failure list read from
`ingestion_results.json` (latest persisted record per document, including the
error detail).

### GET /api/v1/admin/evaluation/latest

The latest offline evaluation report (`data/eval/eval_report.json`) with
`generated_at`, `dataset`, `total_cases`, `pass_rate` and the full report
under `report`. `404` when no report exists, `500` when it is corrupt.

### GET /api/v1/admin/retrieval/analytics

Request analytics aggregated from the in-memory audit log: `total_requests`,
per-path `requests` / `errors` (status ≥ 500) / `avg_latency_ms`, and per-user
request counts. Single-process and in-memory only — Prometheus `/metrics`
stays the cross-process source of truth.

## Search (`backend/api/routers/search.py`)

### GET /api/v1/search?q=…&top_k=8

Runs one vector + one keyword task through the retrieval coordinator and
returns raw evidence:

```json
{ "query": "licenciement abusif", "count": 12,
  "results": [ { "document_name": "Code du travail", "article": "39", "authority": "law", "…": "…" } ] }
```

`top_k` ∈ 1–50. `503` if the retriever is unavailable.

## Health & metrics (`backend/api/main.py`)

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness — `{ "status": "ok" }`, no auth |
| `GET /ready` | Readiness — per-backend status (live vs. fallback) |
| `GET /metrics` | Prometheus exposition (see [monitoring.md](monitoring.md)) |

## Errors

Errors return `{ "detail": "…" }` with the appropriate status (`401/403`
auth, `422` validation, `429` rate limit, `5xx` internal). Guardrail
refusals are **200** chat responses with `answer.refused = true` and a
`refusal_reason` — not errors.
