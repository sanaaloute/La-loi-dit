# Security

## Authentication & authorization

- **JWT** — HS256 (`LEGAL_AI_JWT_ALGORITHM`), signed with
  `LEGAL_AI_SECRET_KEY`, expiry `LEGAL_AI_JWT_EXPIRE_MINUTES` (default 60).
  Passwords hashed with bcrypt (minimum length 6 for new passwords).
- **RBAC** — four roles (`backend/core/models.py`):
  `admin` (user management, ingestion, evaluation),
  `legal_expert` (ingestion, human-review queue),
  `user` (chat, own sessions),
  `viewer` (read-only).
- **Sessions** — single active session per user/device (`X-Device-Id`),
  refresh tokens stored server-side and **rotated on every use** (a replayed
  token fails). Logout, password change and password reset revoke all
  sessions and refresh tokens.
- **Turn identity always comes from the JWT.** The deprecated
  `ChatRequest.user_id` field is ignored for authenticated callers, so a
  forged id cannot read another user's memories or write into another
  user's history. Sessions carry an owner record: presenting another
  user's `session_id` to a chat endpoint is rejected (403), and the memory
  store's degraded-mode mirror only ever serves the session's owner.
- **WebSocket chat** (`/api/v1/ws/chat`): outside development a valid access
  token is required (first-message `token` field preferred; the legacy
  `?token=` query param is deprecated — credentials in URLs end up in access
  logs). WS calls pass the same budget checks as HTTP chat and have their own
  per-user rate window (`LEGAL_AI_WS_RATE_LIMIT_PER_MINUTE`, default 10).

## Production boot checks

The application **refuses to boot in production** when
`LEGAL_AI_SECRET_KEY` is unset or the public default — with a known secret
anyone can forge an admin JWT. It also warns when CORS origins include
loopback addresses or the rate limit is still the permissive dev default.

## Upload security (`backend/core/upload_security.py`)

Every upload endpoint (chat attachments, dossiers, corpus documents, admin
legal-docs, avatars) goes through the same layered checks, cheapest first:

1. **Capped streaming read** — files are read in chunks and aborted at the
   size cap; `Content-Length` is never trusted (chunked clients cannot
   exhaust memory).
2. **Magic-byte sniffing** — content must match the declared extension
   (`.exe` renamed `.pdf` is rejected with 415); executable signatures
   (PE/ELF/Mach-O/scripts) are rejected regardless of extension.
3. **ZIP-bomb guard** — docx/xlsx central directories are inspected before
   python-docx/openpyxl parse them: member count, total uncompressed size
   and compression ratio are bounded
   (`LEGAL_AI_UPLOAD_ZIP_MAX_*`).
4. **Resource caps** — user-facing PDFs are page-capped
   (`LEGAL_AI_ATTACHMENT_PDF_MAX_PAGES`, 200) and OCR-capped
   (`LEGAL_AI_ATTACHMENT_OCR_MAX_PAGES`, 25); the OCR subprocess timeout is
   clamped (`LEGAL_AI_OCR_MAX_TIMEOUT_SECONDS`, 600). Corpus ingestion keeps
   its own unbounded settings for long legal texts.
5. **ClamAV scanning** — optional clamd INSTREAM scan
   (`LEGAL_AI_UPLOAD_AV_ENABLED=true`, `clamav` compose service); production
   fails closed when the scanner is unreachable.
6. Avatars are additionally **re-encoded with Pillow** — the stored file is
   guaranteed to be a real image, stripped of appended payloads.

## Rate limiting & brute-force

Three layers: Nginx (`limit_req_zone`, 10 r/s per IP, burst 20, 429 on
excess), the in-app limiter (per-user/IP per-second and per-minute windows,
shared via Redis across workers) and, on top of it:

- a strict per-IP bucket on the credential endpoints
  (`/auth/token`, `/auth/register`, `/auth/password-reset/*`,
  `LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE`, default 5/min);
- a per-identifier **login lockout**
  (`backend/security/login_guard.py`): 10 consecutive failures lock the
  account identifier for 15 minutes (generic 429 — no account-existence
  leak).

## Guardrails

- **Input** (`backend/guardrails/input_guard.py` via the
  `input_guardrail` node): prompt injection, jailbreak, sensitive-info,
  role-hijacking and tool-abuse detection. Blocked queries terminate in the
  `refusal` node with a bilingual explanation and are audit-logged;
  sanitizable ones continue with the sanitized query.
- **Document injection screening** (`document_guard`): instructions embedded
  in retrieved chunks **and uploaded attachments** are neutralized before
  reaching the prompt; uploaded documents always lose conflicts to legal
  sources (authority weighting).
- **Output** (`output_guardrail` node — currently **not wired into the chat
  graph**): unsafe-legal-advice detection, confidence thresholds (warning <
  0.55, human review < 0.40), mandatory legal disclaimer on every answer.
- **Citation verification**: fabricated citations are programmatically
  removed — the model cannot cite what was not retrieved.

## HTTP security headers

Set by `SecurityHeadersMiddleware` on every API response (429s included) and
mirrored in `docker/nginx/nginx.conf`: `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy`, a strict API CSP, and HSTS (the
TLS terminator is upstream). Dev-only interactive docs (`/docs`) skip CSP so
their CDN assets keep loading.

## Public share links

`POST /share` preferably references a **stored** assistant message
(`{session_id, index}`, owner-scoped) which the server snapshots — clients
no longer publish arbitrary content under the platform's domain. The legacy
raw-content body is HTML-sanitized and deprecated. Shares are capped per
user (`LEGAL_AI_SHARE_MAX_PER_USER`, 100) and `DELETE /share/{token}`
revokes a link.

## Error & metrics hygiene

- Domain 4xx errors keep their messages; **500 responses are generic** with
  a correlation id — exception details (paths, SQL, provider internals) only
  appear in the logs.
- `GET /metrics` requires `LEGAL_AI_METRICS_TOKEN` as Bearer when set, and
  answers 404 in production otherwise (open in development).

## Sandbox isolation

Agent tools (e.g. a code-execution helper for date arithmetic) run in the
`backend/sandbox/` subsystem: no network access, CPU/time limits, a
restricted builtins set, and no filesystem outside a scratch directory.
Tools are allow-listed; anything not registered is unreachable from the
LLM.

## Audit logging & data retention

Security-relevant requests are recorded in the in-memory audit ring buffer
(admin-only) and the structured HTTP log. User prompts are persisted for the
admin audit trail (`user_prompts` table); chat attachments expire after
`LEGAL_AI_CHAT_ATTACHMENT_TTL_HOURS` (24 h); dossiers and their files are
deleted with their owner. Account deletion purges sessions, memories,
prompts, bookmarks, shares, push tokens, attachments and the avatar.

## Secrets handling

- All secrets come from `LEGAL_AI_*` env vars / `.env` (gitignored);
  nothing is hard-coded.
- LLM API keys live only in the server environment; they are never exposed
  through the API, traces (Langfuse keys are server-side) or logs.
- Boot fails in production when `LEGAL_AI_SECRET_KEY` has the default value
  (see "Production boot checks" above).

## Dependency & supply-chain hygiene

Pinned base images, non-root container user, CI build checks, plus
`dependabot.yml` (pip/npm weekly, document-parser group) and a scheduled
`pip-audit`/`npm audit` report (`security.yml` workflow).

## Threat model & mitigations

| Threat | Mitigation |
|---|---|
| Prompt injection via user query or uploaded document | input guardrail patterns + refusal path; document-injection screening; bounded retries prevent loop-based abuse |
| Jailbreak / role hijacking | same guardrail flags (`jailbreak`, `role_hijacking`) |
| Malware / unwanted uploads | capped streaming reads, magic-byte sniffing, executable blocklist, ZIP-bomb guard, optional ClamAV, avatar re-encoding |
| Cross-user data access | JWT-derived identity everywhere (deprecated client user_id ignored), owner-scoped stores, 404 on foreign resources |
| Hallucinated legal advice | grounded-answer policy, citation verification, confidence thresholds, human-review escalation, disclaimer |
| Data exfiltration via tools | sandboxed tools, allow-list, no network in sandbox |
| Credential theft / brute force | env-only secrets, bcrypt, short-lived JWTs, rotated refresh tokens, login lockout, strict auth rate bucket |
| Session abuse | single session per device, revocation on logout/password change/reset, WS auth required in production |
| Public-content abuse | server-side share snapshots, HTML sanitization, per-user share quota |
| DoS / cost abuse | Nginx + app + WS rate limits, bounded retry budgets, LLM timeouts, upload size/page/OCR caps, clamped OCR timeouts |
| Information disclosure | generic 500s with correlation ids, gated /metrics, docs UI hidden outside development |
| Supply-chain / image tampering | pinned base images, non-root container user, CI build checks, dependabot + pip-audit/npm audit |
| Stale legal information presented as current | document versioning, effective-date metadata, freshness monitor (see [operations.md](operations.md)) |
