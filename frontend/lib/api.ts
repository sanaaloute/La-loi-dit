// API client for the Burkina Faso Legal AI backend.
// TypeScript interfaces mirror backend/core/models.py exactly.

// ---------------------------------------------------------------------------
// Types (mirror of backend/core/models.py)
// ---------------------------------------------------------------------------

export type AuthorityLevel =
  | "constitution"
  | "treaty_ohada"
  | "law"
  | "amended_law"
  | "decree"
  | "order"
  | "ministerial_circular"
  | "official_gazette"
  | "case_law"
  | "official_press_release"
  | "official_news"
  | "uploaded_document"
  | "trusted_legal_site"
  | "news"
  | "blog"
  | "unknown";

export interface Citation {
  label: string;
  chunk_id?: string | null;
  document_name: string;
  article?: string | null;
  law_number?: string | null;
  url?: string | null;
  verified: boolean;
}

export interface EvidenceChunk {
  chunk_id: string;
  document_id?: string;
  document_name: string;
  content: string;
  article?: string | null;
  section?: string | null;
  page?: number | null;
  publication_date?: string | null;
  effective_date?: string | null;
  government_body?: string | null;
  url?: string | null;
  source_kind: string;
  authority: AuthorityLevel | string;
  language?: string;
  parent_chunk_id?: string | null;
  version?: number;
  confidence: number;
  retrieval_score: number;
  rerank_score: number;
  metadata: Record<string, unknown>;
  /** Child excerpts grouped under an expanded parent chunk (when present). */
  child_chunks?: EvidenceChunk[];
}

export interface ConflictReport {
  topic: string;
  kept_chunk_id: string;
  dropped_chunk_id: string;
  reason: string;
  resolved: boolean;
}

export type SupportLevel = "direct" | "indirect" | "insufficient" | "contradictory";

export interface ClaimSource {
  chunk_id: string;
  document_name: string;
  article?: string | null;
  support_level: SupportLevel;
}

export interface Claim {
  claim_id: string;
  text: string;
  support_level: SupportLevel;
  sources: ClaimSource[];
  verification_note?: string | null;
}

export interface ConfidenceBreakdown {
  source_confidence: number;
  retrieval_confidence: number;
  legal_support_confidence: number;
  temporal_confidence: number;
  citation_confidence: number;
  coverage: number;
}

export interface FinalAnswer {
  answer: string;
  citations: Citation[];
  evidence: EvidenceChunk[];
  confidence: number;
  confidence_breakdown?: ConfidenceBreakdown | null;
  claims?: Claim[];
  language: string;
  warnings: string[];
  conflicts: ConflictReport[];
  requires_human_review: boolean;
  refused: boolean;
  refusal_reason?: string | null;
  metadata?: Record<string, unknown>;
}

export interface ChatRequest {
  query: string;
  session_id?: string | null;
  user_id?: string | null;
  language?: string | null;
  scenario_date?: string | null; // YYYY-MM-DD
  attachment_ids?: string[]; // ids from uploadChatAttachment (pro/cabinet)
  folder_id?: string | null; // linked case folder for persistent case memory + docs
}

export interface ChatAttachment {
  id: string;
  name: string;
  kind: "document" | "image" | "audio";
  size_bytes: number;
  char_count: number;
  created_at: string;
}

/** Upload one file (document/image/audio, ≤10 MB) for use as chat context. */
export async function uploadChatAttachment(file: File, token: string): Promise<ChatAttachment> {
  const form = new FormData();
  form.append("file", file, file.name);
  const res = await apiFetch("/chat/attachments", { method: "POST", token, body: form });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'envoi du fichier (${res.status})`, res.status);
  }
  return (await res.json()) as ChatAttachment;
}

export interface ChatResponse {
  session_id: string;
  answer: FinalAnswer;
  trace: string[];
  latency_ms: number;
  trace_id: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  role: string;
}

export type Tier = "gratuit" | "pro" | "cabinet";

export interface UserFeatures {
  export: string[];
  drafting: boolean;
  priority?: boolean;
}

export interface UserProfile {
  id: string;
  email: string;
  phone?: string;
  name?: string | null;
  role: string;
  tier: Tier;
  workspace_id?: string | null;
  workspace_name: string;
  features: UserFeatures;
}

export interface ChatSessionSummary {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface ChatSessionList {
  sessions: ChatSessionSummary[];
}

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
  answer: FinalAnswer | null;
  created_at: string;
  /** Per-session position (0, 1, 2, …) — matches a prompt to its answer. */
  index?: number;
}

export interface ChatSessionDetail {
  session_id: string;
  messages: HistoryMessage[];
}

export type DraftFieldType = "text" | "textarea" | "date" | "number" | "select";

export interface DraftField {
  name: string;
  label: string;
  type: DraftFieldType;
  required: boolean;
  placeholder: string;
  options: string[];
}

export type DraftCategory = "contract" | "case";

export interface DraftTemplate {
  id: string;
  category: DraftCategory;
  label: string;
  description: string;
  fields: DraftField[];
}

export interface DraftTemplateList {
  templates: DraftTemplate[];
}

export interface DraftRequest {
  template_id: string;
  fields: Record<string, string>;
  instructions?: string;
}

export interface DraftResponse {
  title: string;
  template_id: string;
  draft_markdown: string;
  citations: Citation[];
  warnings: string[];
  requires_human_review: boolean;
  latency_ms: number;
}

export interface UsageDay {
  day: string; // YYYY-MM-DD
  tokens_in: number;
  tokens_out: number;
  requests: number;
}

export interface CreditsState {
  enabled: boolean;
  /** Current AI-credit balance (null while the cycle is not opened). */
  balance: number | null;
  monthly_credits: number;
  /** ISO date when the balance resets to the monthly allotment. */
  reset_at: string;
}

export interface UsageResponse {
  tier: Tier;
  daily_budget: number; // backward-compatible alias of daily_token_budget
  daily_token_budget: number;
  today: { tokens_in: number; tokens_out: number; requests: number };
  remaining_tokens: number;
  credits: CreditsState;
  history: UsageDay[]; // last 30 days, most recent first; zero-activity days omitted
}

export type StreamEvent =
  | { type: "update"; node: string; update: Record<string, unknown> }
  | { type: "node_start"; node: string }
  | { type: "reasoning_delta"; node: string; text: string }
  | { type: "delta"; text: string }
  | { type: "delta_reset" }
  | { type: "final"; response: ChatResponse }
  | { type: "cancelled" }
  | { type: "error"; detail: string };

export interface FeedbackPayload {
  trace_id: string;
  score: "thumbs-up" | "thumbs-down";
  comment?: string;
}

// ---------------------------------------------------------------------------
// Pipeline definition (fixed order, French labels)
// ---------------------------------------------------------------------------

export interface PipelineNode {
  id: string;
  label: string;
}

export const PIPELINE_NODES: PipelineNode[] = [
  { id: "input_guardrail", label: "Garde-fou d'entrée" },
  { id: "refusal", label: "Refus" },
  { id: "language_gate", label: "Détection / traduction" },
  { id: "query_router", label: "Analyse de la question" },
  { id: "planner", label: "Planificateur" },
  { id: "context_agent", label: "Agent de contexte" },
  { id: "memory_agent", label: "Agent mémoire" },
  { id: "retrieval_branch", label: "Recherches parallèles" },
  { id: "retrieval_merge", label: "Fusion des preuves" },
  { id: "parent_expansion", label: "Enrichissement des passages" },
  { id: "conflict_resolver", label: "Résolution de conflits" },
  { id: "evidence_ranking", label: "Classement des preuves" },
  { id: "coverage_auditor", label: "Audit de couverture" },
  { id: "reasoning_agent", label: "Raisonnement" },
  { id: "reflection_agent", label: "Réflexion" },
  { id: "response_generator", label: "Génération de la réponse" },
  { id: "claim_verification", label: "Vérification des affirmations" },
  { id: "citation_verification", label: "Vérification des citations" },
  { id: "output_guardrail", label: "Contrôle final" },
];

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------

// When NEXT_PUBLIC_API_URL is set, the browser calls the API directly.
// Otherwise it uses the same-origin "/backend-api" path, which Next.js
// rewrites to the API server-side (the backend does not enable CORS).
const PROXY_BASE = "/backend-api";

export function apiBase(): string {
  const fromEnv = process.env.NEXT_PUBLIC_API_URL;
  if (fromEnv && fromEnv.trim().length > 0) {
    return fromEnv.replace(/\/+$/, "");
  }
  return PROXY_BASE;
}

function apiUrl(path: string): string {
  return `${apiBase()}/api/v1${path}`;
}

// ---------------------------------------------------------------------------
// Auth token storage (localStorage)
// ---------------------------------------------------------------------------

const TOKEN_KEY = "legal_ai_token";
const REFRESH_TOKEN_KEY = "legal_ai_refresh_token";
const DEVICE_ID_KEY = "legal_ai_device_id";
const SESSION_KEY = "legal_ai_session_id";

export const AUTH_CHANGE_EVENT = "legal-ai-auth-change";

function parseJwtPayload(token: string): { exp?: number } | null {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
    return JSON.parse(json) as { exp?: number };
  } catch {
    return null;
  }
}

function notifyAuthChange() {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent(AUTH_CHANGE_EVENT, { detail: { token: getToken() } }),
  );
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  // Presence, not validity: an expired access token is renewed silently by
  // ensureFreshToken()/apiFetch. Only an explicit logout or a failed refresh
  // (clearToken) ends the session — expiry alone must never sign out.
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
  notifyAuthChange();
}

export function clearToken(): void {
  setToken(null);
  clearRefreshToken();
}

export function getRefreshToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(REFRESH_TOKEN_KEY);
}

export function setRefreshToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(REFRESH_TOKEN_KEY, token);
  else window.localStorage.removeItem(REFRESH_TOKEN_KEY);
}

export function clearRefreshToken(): void {
  setRefreshToken(null);
}

function generateDeviceId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function getDeviceId(): string {
  if (typeof window === "undefined") return "";
  let id = window.localStorage.getItem(DEVICE_ID_KEY);
  if (!id) {
    id = generateDeviceId();
    window.localStorage.setItem(DEVICE_ID_KEY, id);
  }
  return id;
}

export function getSessionId(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(SESSION_KEY);
}

export function setSessionId(sessionId: string | null): void {
  if (typeof window === "undefined") return;
  if (sessionId) window.localStorage.setItem(SESSION_KEY, sessionId);
  else window.localStorage.removeItem(SESSION_KEY);
}

function authHeaders(token?: string | null): Record<string, string> {
  const t = token ?? getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

function deviceHeaders(): Record<string, string> {
  const id = getDeviceId();
  return id ? { "X-Device-Id": id } : {};
}

// ---------------------------------------------------------------------------
// Token renewal (refresh-token flow via POST /auth/refresh)
// ---------------------------------------------------------------------------

// Renew the token when it has less than this many seconds left.
const REFRESH_THRESHOLD_S = 5 * 60;

function tokenSecondsLeft(token: string): number | null {
  const payload = parseJwtPayload(token);
  if (!payload?.exp) return null;
  return payload.exp - Date.now() / 1000;
}

let refreshInFlight: Promise<string | null> | null = null;

async function requestRefreshWithToken(refreshToken: string): Promise<string | null> {
  try {
    const res = await fetch(apiUrl("/auth/refresh"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...deviceHeaders(),
      },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!res.ok) {
      if (res.status === 401) clearToken();
      return null;
    }
    const data = (await res.json()) as TokenResponse;
    setToken(data.access_token);
    setRefreshToken(data.refresh_token);
    return data.access_token;
  } catch {
    // Network error: keep the current token, it is still valid for a while.
    return null;
  }
}

async function requestRefreshLegacy(accessToken: string): Promise<string | null> {
  // Old sliding-session flow for clients that upgraded from a version without
  // refresh tokens. This path issues a refresh token and stores it.
  try {
    const res = await fetch(apiUrl("/auth/refresh"), {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}`, ...deviceHeaders() },
    });
    if (!res.ok) {
      if (res.status === 401) clearToken();
      return null;
    }
    const data = (await res.json()) as TokenResponse;
    setToken(data.access_token);
    setRefreshToken(data.refresh_token);
    return data.access_token;
  } catch {
    return null;
  }
}

/**
 * Return a valid access token, using the stored refresh token when the access
 * token is missing or close to expiry. Returns null when no session is stored
 * or the session is over (the user must log in again).
 */
export function ensureFreshToken(): Promise<string | null> {
  if (typeof window === "undefined") return Promise.resolve(null);

  const token = window.localStorage.getItem(TOKEN_KEY);
  if (token) {
    const secondsLeft = tokenSecondsLeft(token);
    if (secondsLeft !== null && secondsLeft > REFRESH_THRESHOLD_S) {
      return Promise.resolve(getToken());
    }
  }

  const refreshToken = getRefreshToken();
  if (refreshToken) {
    if (!refreshInFlight) {
      refreshInFlight = requestRefreshWithToken(refreshToken).finally(() => {
        refreshInFlight = null;
      });
    }
    return refreshInFlight;
  }

  // Legacy path: a valid access token can still slide while it is non-expired.
  if (!token) return Promise.resolve(null);
  const secondsLeft = tokenSecondsLeft(token);
  if (secondsLeft === null) {
    return Promise.resolve(getToken());
  }
  if (secondsLeft <= 0) {
    clearToken();
    return Promise.resolve(null);
  }
  if (!refreshInFlight) {
    refreshInFlight = requestRefreshLegacy(token).finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

interface ApiFetchOptions extends RequestInit {
  token?: string | null;
}

async function apiFetch(path: string, options: ApiFetchOptions = {}): Promise<Response> {
  const { token, ...fetchOptions } = options;
  // Renew a soon-to-expire token before the request so a valid session never
  // dies mid-call (auth endpoints are excluded: they manage tokens directly).
  if (!path.startsWith("/auth/") && (token ?? getToken())) {
    await ensureFreshToken();
  }
  const headers: Record<string, string> = {
    ...(fetchOptions.headers as Record<string, string> ?? {}),
    ...authHeaders(token),
    ...deviceHeaders(),
  };
  const res = await fetch(apiUrl(path), {
    ...fetchOptions,
    headers,
  });

  // Try one silent refresh on 401, then replay the request. Only log out if
  // the refresh also fails, so transient session mismatches do not kick users
  // back to the login screen.
  if (res.status === 401 && !path.startsWith("/auth/")) {
    const refreshed = await ensureFreshToken();
    if (refreshed) {
      const retryHeaders: Record<string, string> = {
        ...(fetchOptions.headers as Record<string, string> ?? {}),
        ...authHeaders(token),
        ...deviceHeaders(),
      };
      const retry = await fetch(apiUrl(path), {
        ...fetchOptions,
        headers: retryHeaders,
      });
      if (retry.status === 401) {
        clearToken();
      }
      return retry;
    }
    clearToken();
  }
  return res;
}

// ---------------------------------------------------------------------------
// API calls
// ---------------------------------------------------------------------------

export async function login(username: string, password: string): Promise<TokenResponse> {
  const res = await apiFetch("/auth/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec de connexion (${res.status})`);
  }
  const data = (await res.json()) as TokenResponse;
  setRefreshToken(data.refresh_token);
  return data;
}

export async function register(
  identifier: { email?: string; phone?: string },
  password: string,
  name?: string,
): Promise<TokenResponse> {
  const res = await apiFetch("/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...(identifier.email ? { email: identifier.email } : {}),
      ...(identifier.phone ? { phone: identifier.phone } : {}),
      password,
      ...(name ? { name } : {}),
    }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec de l'inscription (${res.status})`);
  }
  const data = (await res.json()) as TokenResponse;
  setRefreshToken(data.refresh_token);
  return data;
}

export async function me(token?: string | null): Promise<UserProfile> {
  const res = await apiFetch("/auth/me", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec de la récupération du profil (${res.status})`);
  }
  return (await res.json()) as UserProfile;
}

export async function usageMe(token?: string | null): Promise<UsageResponse> {
  const res = await apiFetch("/usage/me", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de l'usage (${res.status})`, res.status);
  }
  return (await res.json()) as UsageResponse;
}

export async function listSessions(token?: string | null): Promise<ChatSessionList> {
  const res = await apiFetch("/chat/sessions", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec du chargement de l'historique (${res.status})`);
  }
  return (await res.json()) as ChatSessionList;
}

export async function getSession(sessionId: string, token?: string | null): Promise<ChatSessionDetail> {
  const res = await apiFetch(`/chat/sessions/${encodeURIComponent(sessionId)}`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec du chargement de la conversation (${res.status})`);
  }
  return (await res.json()) as ChatSessionDetail;
}

export interface RunStatus {
  running: boolean;
  node?: string | null;
}

/** Best-effort status of an in-flight run. Returns null when the status is
 * unreadable (network down): an unreadable status must never count as
 * "not running". */
export async function getRunStatus(
  sessionId: string,
  token?: string | null,
): Promise<RunStatus | null> {
  try {
    const res = await apiFetch(`/chat/sessions/${encodeURIComponent(sessionId)}/run`, { token });
    if (!res.ok) return null;
    return (await res.json()) as RunStatus;
  } catch {
    return null;
  }
}

/** Delete a conversation (204 on success; 404 when not the owner). */
export async function deleteSession(sessionId: string, token?: string | null): Promise<void> {
  const res = await apiFetch(`/chat/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression de la conversation (${res.status})`, res.status);
  }
}

export async function listDraftTemplates(token?: string | null): Promise<DraftTemplateList> {
  const res = await apiFetch("/draft/templates", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des modèles de documents (${res.status})`, res.status);
  }
  return (await res.json()) as DraftTemplateList;
}

export async function createDraft(payload: DraftRequest, token?: string | null): Promise<DraftResponse> {
  const res = await apiFetch("/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la génération du document (${res.status})`, res.status);
  }
  return (await res.json()) as DraftResponse;
}

export async function chat(request: ChatRequest, token?: string | null): Promise<ChatResponse> {
  const res = await apiFetch("/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Erreur du serveur (${res.status})`, res.status);
  }
  return (await res.json()) as ChatResponse;
}

/**
 * Stream a chat query over SSE using fetch + ReadableStream (EventSource
 * cannot send Authorization headers). Calls `onEvent` for each parsed
 * `data:` frame. Throws on HTTP-level failures so the caller can fall back
 * to POST /chat. `onAccepted` fires once the backend has opened the stream.
 */
export async function streamChat(
  request: ChatRequest,
  onEvent: (event: StreamEvent) => void,
  token?: string | null,
  signal?: AbortSignal,
  onAccepted?: () => void,
): Promise<void> {
  const params = new URLSearchParams({ query: request.query });
  if (request.session_id) params.set("session_id", request.session_id);
  if (request.language) params.set("language", request.language);
  if (request.scenario_date) params.set("scenario_date", request.scenario_date);
  if (request.attachment_ids?.length) params.set("attachments", request.attachment_ids.join(","));
  if (request.folder_id) params.set("folder_id", request.folder_id);

  const res = await apiFetch(`/chat/stream?${params.toString()}`, {
    headers: { Accept: "text/event-stream" },
    token,
    signal,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Flux indisponible (${res.status})`, res.status);
  }
  if (!res.body) {
    throw new Error("Flux indisponible (pas de corps de réponse)");
  }
  onAccepted?.();

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sawFinal = false;

  // Silence watchdog: the backend emits a heartbeat every ~10 s, so ~15 s
  // with no bytes at all means the connection is dead or the stream is being
  // buffered by an intermediary (mobile carrier proxies commonly buffer
  // text/event-stream — on those paths no frame ever arrives). Fail fast so
  // the caller switches to history polling instead of staring at a dead
  // stream; mobile OS suspend/resume cycles also drop sockets silently.
  const SILENCE_TIMEOUT_MS = 15_000;
  let silenceTimer: ReturnType<typeof setTimeout> | undefined;
  const readChunk = (): Promise<ReadableStreamReadResult<Uint8Array>> =>
    new Promise((resolve, reject) => {
      silenceTimer = setTimeout(() => {
        void reader.cancel().catch(() => {});
        reject(new Error("La connexion au serveur s'est interrompue (aucune donnée reçue)."));
      }, SILENCE_TIMEOUT_MS);
      reader.read().then(resolve, reject);
    });

  try {
    for (;;) {
      const result = await readChunk();
      clearTimeout(silenceTimer);
      silenceTimer = undefined;
      const { done, value } = result;
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by a blank line.
      let sepIndex: number;
      while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, sepIndex);
        buffer = buffer.slice(sepIndex + 2);
        for (const line of frame.split("\n")) {
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (!payload) continue;
          try {
            const event = JSON.parse(payload) as StreamEvent;
            if (event.type === "final" || event.type === "cancelled" || event.type === "error") {
              sawFinal = true;
            }
            onEvent(event);
          } catch (err) {
            // A handler error (e.g. backend "error" frame) must propagate.
            if (err instanceof Error && !(err instanceof SyntaxError)) throw err;
            // Ignore malformed frames; the final event or an error will follow.
          }
        }
      }
    }
  } finally {
    if (silenceTimer) clearTimeout(silenceTimer);
  }

  // A stream that ends with no terminal frame was truncated somewhere between
  // the backend and the browser (proxy timeout, worker restart...). Never
  // fail silently: the caller must show an error instead of just stopping.
  if (!sawFinal) {
    throw new Error(
      "Le flux s'est interrompu avant la réponse finale (proxy ou serveur). Réessayez — ou arrêtez et relancez la question.",
    );
  }
}

export async function submitFeedback(payload: FeedbackPayload, token?: string | null): Promise<void> {
  const res = await apiFetch("/chat/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new Error(detail ?? `Échec de l'envoi du feedback (${res.status})`);
  }
}

/** Ask the backend to stop an in-flight chat run (UI stop button). */
export async function cancelChat(sessionId: string, token?: string | null): Promise<void> {
  try {
    const res = await apiFetch("/chat/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      token,
      body: JSON.stringify({ session_id: sessionId }),
    });
    if (!res.ok) {
      // The run keeps going server-side when the cancel never lands — surface
      // it instead of failing silently while the user thinks they stopped it.
      console.warn("cancelChat failed", res.status);
    }
  } catch (err) {
    // Best effort: the local AbortController already stops the client side.
    console.warn("cancelChat failed", err);
  }
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function safeDetail(res: Response): Promise<string | null> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (body.detail != null) return JSON.stringify(body.detail);
  } catch {
    // not JSON
  }
  return null;
}

// ---------------------------------------------------------------------------
// Export
// ---------------------------------------------------------------------------

export type ExportFormat = "pdf" | "word" | "csv";

export interface ExportItem {
  query: string;
  answer: FinalAnswer;
}

export interface ExportRequest {
  query: string;
  answer?: FinalAnswer;
  /** When set, exports these exchanges instead of the single query/answer. */
  items?: ExportItem[];
  session_id: string;
  latency_ms: number;
}

export async function exportAnswer(format: ExportFormat, payload: ExportRequest, token?: string | null): Promise<Blob> {
  const res = await apiFetch(`/export/${format}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Export failed (${res.status})`, res.status);
  }
  return res.blob();
}

export async function exportMarkdown(payload: ExportRequest, token?: string | null): Promise<Blob> {
  const res = await apiFetch("/export/md", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Export failed (${res.status})`, res.status);
  }
  return res.blob();
}

/**
 * Export a generated draft by wrapping it in the FinalAnswer shape the
 * export endpoints expect, then reusing the standard export calls.
 */
export async function exportDraft(
  draft: DraftResponse,
  format: ExportFormat | "md",
  token?: string | null,
): Promise<Blob> {
  const answer: FinalAnswer = {
    answer: draft.draft_markdown,
    citations: draft.citations,
    evidence: [],
    confidence: 1,
    language: "fr",
    warnings: draft.warnings,
    conflicts: [],
    requires_human_review: draft.requires_human_review,
    refused: false,
    metadata: {},
  };
  const payload: ExportRequest = {
    query: draft.title,
    answer,
    session_id: draft.template_id,
    latency_ms: draft.latency_ms,
  };
  return format === "md" ? exportMarkdown(payload, token) : exportAnswer(format, payload, token);
}

// ---------------------------------------------------------------------------
// Corpus browser (backend/api/routers/sources.py + articles.py + search.py)
// ---------------------------------------------------------------------------

export interface SourceListItem {
  document_id: string;
  document_name: string;
  version: number;
  chunk_count: number;
  /** Corpus folder: bf | ohada | uemoa | cima | … ("" when unknown). */
  folder: string;
  status: string;
  authority: string;
  document_type: string;
  law_number: string;
  publication_date: string;
  legal_domains: string[];
}

export interface ArticleIndexEntry {
  article: string;
  section: string;
  page: number | null;
  preview: string;
}

export interface SourceContentBlock {
  page: number | null;
  text: string;
}

export interface SourceContent {
  document_id: string;
  structured: boolean;
  blocks: SourceContentBlock[];
}

export interface ArticleChunk {
  chunk_id: string;
  document_id: string;
  document_name: string;
  content: string;
  article?: string | null;
  section?: string | null;
  page?: number | null;
  publication_date?: string | null;
  effective_date?: string | null;
  url?: string | null;
  authority?: string | null;
  metadata: Record<string, unknown>;
}

/** GET /articles/{doc}/{article} returns every matching chunk (404 if none). */
export interface ArticleLookupResponse {
  document_id: string;
  article: string;
  count: number;
  chunks: ArticleChunk[];
}

export interface SearchResponse {
  query: string;
  count: number;
  results: EvidenceChunk[];
}

export async function listSources(token?: string | null): Promise<SourceListItem[]> {
  const res = await apiFetch("/sources", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des sources (${res.status})`, res.status);
  }
  return (await res.json()) as SourceListItem[];
}

export async function listSourceArticles(
  documentId: string,
  token?: string | null,
): Promise<ArticleIndexEntry[]> {
  const res = await apiFetch(`/sources/${encodeURIComponent(documentId)}/articles`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des articles (${res.status})`, res.status);
  }
  return (await res.json()) as ArticleIndexEntry[];
}

export async function getSourceContent(
  documentId: string,
  token?: string | null,
): Promise<SourceContent> {
  const res = await apiFetch(`/sources/${encodeURIComponent(documentId)}/content`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement du texte (${res.status})`, res.status);
  }
  return (await res.json()) as SourceContent;
}

// ---------------------------------------------------------------------------
// Démarches administratives (service-public.gov.bf life-event guides)
// ---------------------------------------------------------------------------

export interface ProcedureItem {
  slug: string;
  title: string;
  theme: string;
  public: string;
  cost: string;
  delay: string;
  description: string;
  updated_at: string;
  url: string;
}

export interface ProcedureGuide {
  slug: string;
  title: string;
  subtitle: string;
  url: string;
  procedures: ProcedureItem[];
}

export interface ProceduresResponse {
  guides: ProcedureGuide[];
  total_procedures: number;
  themes: ThemeGroup[];
}

export interface ThematicProcedure {
  slug: string;
  title: string;
  theme: string;
  summary: string;
  url: string;
}

export interface ThemeGroup {
  slug: string;
  procedures: ThematicProcedure[];
}

export async function listProcedures(token?: string | null): Promise<ProceduresResponse> {
  const res = await apiFetch("/procedures", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des démarches (${res.status})`, res.status);
  }
  return (await res.json()) as ProceduresResponse;
}

export async function getArticle(
  documentId: string,
  article: string,
  token?: string | null,
): Promise<ArticleLookupResponse> {
  const res = await apiFetch(
    `/articles/${encodeURIComponent(documentId)}/${encodeURIComponent(article)}`,
    { token },
  );
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Article introuvable (${res.status})`, res.status);
  }
  return (await res.json()) as ArticleLookupResponse;
}

/** Hybrid corpus search (vector + keyword), evidence chunks ranked. */
export async function searchCorpus(
  q: string,
  topK = 10,
  token?: string | null,
): Promise<SearchResponse> {
  const res = await apiFetch(`/search?q=${encodeURIComponent(q)}&top_k=${topK}`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la recherche (${res.status})`, res.status);
  }
  return (await res.json()) as SearchResponse;
}

// ---------------------------------------------------------------------------
// Freshness feed (backend/api/routers/freshness.py)
// ---------------------------------------------------------------------------

export interface FreshnessEvent {
  source_name: string;
  url: string;
  kind: string;
  detected_at: string; // ISO 8601
  detail: string;
  metadata: Record<string, unknown>;
}

export async function listFreshnessEvents(
  limit = 10,
  token?: string | null,
): Promise<FreshnessEvent[]> {
  const res = await apiFetch(`/freshness/events?limit=${limit}`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des nouveautés (${res.status})`, res.status);
  }
  return (await res.json()) as FreshnessEvent[];
}

// ---------------------------------------------------------------------------
// Bookmarks (backend/api/routers/bookmarks.py)
// ---------------------------------------------------------------------------

export interface Bookmark {
  id: string;
  query: string;
  answer: string;
  confidence: number;
  session_id: string;
  created_at: string;
}

export interface BookmarkInput {
  query: string;
  answer: string;
  confidence: number;
  session_id: string;
}

export async function addBookmark(payload: BookmarkInput, token?: string | null): Promise<Bookmark> {
  const res = await apiFetch("/bookmarks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'enregistrement du marque-page (${res.status})`, res.status);
  }
  return (await res.json()) as Bookmark;
}

/** Newest-first bookmarks of the current user. */
export async function listBookmarks(token?: string | null): Promise<Bookmark[]> {
  const res = await apiFetch("/bookmarks", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des marque-pages (${res.status})`, res.status);
  }
  return (await res.json()) as Bookmark[];
}

/** 204 on success; 404 when the bookmark is foreign or unknown. */
export async function deleteBookmark(id: string, token?: string | null): Promise<void> {
  const res = await apiFetch(`/bookmarks/${encodeURIComponent(id)}`, {
    method: "DELETE",
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression du marque-page (${res.status})`, res.status);
  }
}

// ---------------------------------------------------------------------------
// Dossiers (backend/api/routers/dossiers.py): personal documents uploaded
// for AI analysis — upload, list, read the extracted text, ask questions.
// ---------------------------------------------------------------------------

export interface Dossier {
  id: string;
  name: string;
  original_name: string;
  extension: string;
  size_bytes: number;
  char_count: number;
  page_count: number;
  status: string; // ready | error
  error: string;
  folder_id: string;
  created_at: string;
}

export interface DossierText {
  dossier: Dossier;
  text: string;
}

export interface DossierAnalysis {
  answer: string;
  truncated: boolean;
  chars_used: number;
}

/** Upload one personal document (PDF/TXT/MD/DOCX) and extract its text. */
export async function uploadDossier(
  file: File,
  title: string,
  token?: string | null,
  folderId?: string,
): Promise<Dossier> {
  const form = new FormData();
  form.append("file", file);
  if (title.trim()) form.append("title", title.trim());
  if (folderId) form.append("folder_id", folderId);
  const res = await apiFetch("/dossiers", { method: "POST", token, body: form });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'envoi du document (${res.status})`, res.status);
  }
  return (await res.json()) as Dossier;
}

/** Newest-first dossiers of the current user. */
export async function listDossiers(token?: string | null): Promise<Dossier[]> {
  const res = await apiFetch("/dossiers", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de vos dossiers (${res.status})`, res.status);
  }
  return (await res.json()) as Dossier[];
}

/** Full extracted text of one dossier (owner-scoped). */
export async function getDossierText(id: string, token?: string | null): Promise<DossierText> {
  const res = await apiFetch(`/dossiers/${encodeURIComponent(id)}/text`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement du document (${res.status})`, res.status);
  }
  return (await res.json()) as DossierText;
}

/** 204 on success; 404 when the dossier is foreign or unknown. */
export async function deleteDossier(id: string, token?: string | null): Promise<void> {
  const res = await apiFetch(`/dossiers/${encodeURIComponent(id)}`, {
    method: "DELETE",
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression du dossier (${res.status})`, res.status);
  }
}

// --- Analysis jobs (async) -------------------------------------------------
//
// Analyses routinely run for several minutes, beyond the 100 s proxy timeout
// of the Cloudflare tunnel in front of the API — a blocking POST got a 524
// while the backend kept working. The backend therefore exposes job
// endpoints: the POST starts the analysis and returns a job id immediately,
// and each polling GET is answered in milliseconds from the shared cache.

interface AnalysisJobStatus {
  status: "running" | "done" | "failed";
  result?: unknown;
  error?: string | null;
}

const ANALYSIS_POLL_INTERVAL_MS = 4_000;
const ANALYSIS_MAX_WAIT_MS = 12 * 60 * 1_000;

async function startAnalysisJob(path: string, body: unknown, token?: string | null): Promise<string> {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Impossible de lancer l'analyse (${res.status})`, res.status);
  }
  return ((await res.json()) as { job_id: string }).job_id;
}

async function pollAnalysisJob<T>(path: string, token?: string | null): Promise<T> {
  const deadline = Date.now() + ANALYSIS_MAX_WAIT_MS;
  for (;;) {
    const res = await apiFetch(path, { token });
    if (res.ok) {
      const job = (await res.json()) as AnalysisJobStatus;
      if (job.status === "done" && job.result) return job.result as T;
      if (job.status === "failed") {
        throw new Error(job.error || "L'analyse a échoué. Réessayez dans quelques instants.");
      }
    } // 404: the job record has not propagated to this worker yet — keep polling
    if (Date.now() >= deadline) {
      throw new Error("L'analyse prend plus de temps que prévu. Réessayez dans quelques instants.");
    }
    await new Promise((resolve) => setTimeout(resolve, ANALYSIS_POLL_INTERVAL_MS));
  }
}

/** Ask one question grounded exclusively on the dossier's text. */
export async function analyzeDossier(
  id: string,
  question: string,
  token?: string | null,
): Promise<DossierAnalysis> {
  const jobId = await startAnalysisJob(
    `/dossiers/${encodeURIComponent(id)}/analyze/jobs`,
    { question },
    token,
  );
  return pollAnalysisJob<DossierAnalysis>(
    `/dossiers/${encodeURIComponent(id)}/analyze/jobs/${jobId}`,
    token,
  );
}

// --- Case folders: group several documents into one case ---

export interface DossierFolder {
  id: string;
  name: string;
  description: string;
  document_count: number;
  created_at: string;
}

export interface FolderAnalysis {
  answer: string;
  mode: string;
  confidence: number;
  citations: { label: string; document_name?: string; article?: string | null; url?: string | null }[];
  documents_used: string[];
  truncated: boolean;
}

/** Create one case folder. */
export async function createFolder(
  name: string,
  description: string,
  token?: string | null,
): Promise<DossierFolder> {
  const res = await apiFetch("/dossiers/folders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ name, description }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la création du dossier (${res.status})`, res.status);
  }
  return (await res.json()) as DossierFolder;
}

/** Newest-first folders of the current user, with document counts. */
export async function listFolders(token?: string | null): Promise<DossierFolder[]> {
  const res = await apiFetch("/dossiers/folders", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de vos dossiers (${res.status})`, res.status);
  }
  return (await res.json()) as DossierFolder[];
}

/** Rename or redescribe one folder. */
export async function updateFolder(
  id: string,
  patch: { name?: string; description?: string },
  token?: string | null,
): Promise<DossierFolder> {
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la mise à jour du dossier (${res.status})`, res.status);
  }
  return (await res.json()) as DossierFolder;
}

/** Delete one folder; with deleteDocuments its documents are removed too. */
export async function deleteFolder(
  id: string,
  deleteDocuments: boolean,
  token?: string | null,
): Promise<void> {
  const res = await apiFetch(
    `/dossiers/folders/${encodeURIComponent(id)}${deleteDocuments ? "?delete_documents=true" : ""}`,
    { method: "DELETE", token },
  );
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression du dossier (${res.status})`, res.status);
  }
}

/** Move one document into a folder (folderId "" unfiles it). */
export async function moveDossier(
  id: string,
  folderId: string,
  token?: string | null,
): Promise<Dossier> {
  const res = await apiFetch(`/dossiers/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ folder_id: folderId }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du déplacement (${res.status})`, res.status);
  }
  return (await res.json()) as Dossier;
}

/**
 * Ask one question about a whole case folder.
 * mode "case": folder documents + legal corpus (full analysis with citations).
 * mode "documents": grounded exclusively on the folder's documents.
 */
export async function analyzeFolder(
  id: string,
  question: string,
  mode: "case" | "documents",
  token?: string | null,
): Promise<FolderAnalysis> {
  const jobId = await startAnalysisJob(
    `/dossiers/folders/${encodeURIComponent(id)}/analyze/jobs`,
    { question, mode },
    token,
  );
  return pollAnalysisJob<FolderAnalysis>(
    `/dossiers/folders/${encodeURIComponent(id)}/analyze/jobs/${jobId}`,
    token,
  );
}

// ---------------------------------------------------------------------------
// Payments & subscriptions (backend/api/routers/payments.py)
//
// The clients only render what the backend serves: plans come from
// GET /payments/plans, checkout is a redirect to the hosted Yengapay page
// returned by POST /payments/intent, and the outcome is polled on
// GET /payments/{id}/status.
// ---------------------------------------------------------------------------

export interface Plan {
  tier: Tier;
  label: string;
  tagline: string;
  price_xof: number;
  currency: string;
  period_days: number;
  purchasable: boolean;
  highlight: boolean;
  monthly_credits: number;
  perks: string[];
}

export interface PlansResponse {
  plans: Plan[];
  payments_enabled: boolean;
  currency: string;
}

export type PaymentStatus = "pending" | "paid" | "failed" | "cancelled";

export interface PaymentRecord {
  id: string;
  reference: string;
  tier_target: string;
  amount_xof: number;
  status: PaymentStatus;
  checkout_url: string;
  created_at: string;
  paid_at: string;
}

export interface PaymentIntentResponse {
  payment_id: string;
  reference: string;
  tier: string;
  amount_xof: number;
  checkout_url: string;
}

export interface PaymentStatusResponse {
  payment_id: string;
  reference: string;
  status: PaymentStatus;
  tier_target: string;
  amount_xof: number;
  paid_at: string;
  /** Only re-exposed while the purchase is still payable. */
  checkout_url: string;
  /** The account's tier after any reconciliation done by this call. */
  current_tier: Tier;
}

/** Public plan catalog for the pricing page (no auth required). */
export async function listPlans(): Promise<PlansResponse> {
  const res = await apiFetch("/payments/plans");
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des offres (${res.status})`, res.status);
  }
  return (await res.json()) as PlansResponse;
}

/** Create one purchase and its hosted Yengapay checkout URL. */
export async function createPaymentIntent(
  tier: string,
  token?: string | null,
): Promise<PaymentIntentResponse> {
  const res = await apiFetch("/payments/intent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ tier }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Impossible d'initier le paiement (${res.status})`, res.status);
  }
  return (await res.json()) as PaymentIntentResponse;
}

/** The caller's purchase history, newest first. */
export async function myPayments(token?: string | null): Promise<PaymentRecord[]> {
  const res = await apiFetch("/payments/me", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des paiements (${res.status})`, res.status);
  }
  return ((await res.json()) as { payments: PaymentRecord[] }).payments;
}

/** One purchase's status (owner-scoped), reconciled live by the backend. */
export async function paymentStatus(
  paymentId: string,
  token?: string | null,
): Promise<PaymentStatusResponse> {
  const res = await apiFetch(`/payments/${encodeURIComponent(paymentId)}/status`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la vérification du paiement (${res.status})`, res.status);
  }
  return (await res.json()) as PaymentStatusResponse;
}

/**
 * localStorage key holding the payment id of an in-flight checkout, written
 * before the redirect to Yengapay so the return page can pick the flow up.
 */
export const PENDING_PAYMENT_KEY = "yaw_pending_payment";

// ---------------------------------------------------------------------------
// Public answer sharing (backend/api/routers/share.py)
// ---------------------------------------------------------------------------

export interface ShareInput {
  query: string;
  answer: string;
  citations: Citation[];
  confidence: number;
}

/** Preferred share payload: reference a STORED assistant message; the
 * server snapshots its real content (anti-abuse). `sessionId` alone shares
 * the latest assistant message of the session. */
export interface ShareSessionInput {
  session_id: string;
  index?: number;
}

export interface ShareResponse {
  token: string;
  /** "/partage/<token>" — prepend window.location.origin for the public URL. */
  url_path: string;
}

export interface SharedAnswer {
  query: string;
  answer: string;
  citations: Citation[];
  confidence: number;
  created_at: string;
}

export async function createShare(
  payload: ShareInput | ShareSessionInput,
  token?: string | null,
): Promise<ShareResponse> {
  const res = await apiFetch("/share", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la création du lien de partage (${res.status})`, res.status);
  }
  return (await res.json()) as ShareResponse;
}

/** PUBLIC endpoint (no auth required): read a shared answer snapshot. */
export async function getSharedAnswer(shareToken: string): Promise<SharedAnswer> {
  const res = await apiFetch(`/share/${encodeURIComponent(shareToken)}`);
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Lien de partage invalide ou expiré (${res.status})`, res.status);
  }
  return (await res.json()) as SharedAnswer;
}

// ---------------------------------------------------------------------------
// Preferences & memories (backend/api/routers/auth.py)
// ---------------------------------------------------------------------------

export interface PreferencesResponse {
  preferences: Record<string, unknown>;
}

export async function getPreferences(token?: string | null): Promise<PreferencesResponse> {
  const res = await apiFetch("/auth/me/preferences", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des préférences (${res.status})`, res.status);
  }
  return (await res.json()) as PreferencesResponse;
}

/** The backend merges `preferences` into the stored set and returns the result. */
export async function putPreferences(
  preferences: Record<string, unknown>,
  token?: string | null,
): Promise<PreferencesResponse> {
  const res = await apiFetch("/auth/me/preferences", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ preferences }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'enregistrement des préférences (${res.status})`, res.status);
  }
  return (await res.json()) as PreferencesResponse;
}

export interface MemoryEntry {
  id: string;
  kind: string;
  content: string;
  created_at: string;
  last_accessed: string;
}

export interface MemoriesResponse {
  memories: MemoryEntry[];
}

export async function listMemories(token?: string | null): Promise<MemoriesResponse> {
  const res = await apiFetch("/auth/me/memories", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de la mémoire (${res.status})`, res.status);
  }
  return (await res.json()) as MemoriesResponse;
}

/** Erase everything the assistant remembers about the current user (204). */
export async function eraseMemories(token?: string | null): Promise<void> {
  const res = await apiFetch("/auth/me/memories", { method: "DELETE", token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'effacement de la mémoire (${res.status})`, res.status);
  }
}

/** Revoke the server-side session (204); callers must also discard the token. */
export async function logout(token?: string | null): Promise<void> {
  const res = await apiFetch("/auth/logout", { method: "POST", token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la déconnexion (${res.status})`, res.status);
  }
}

/** Permanently delete the caller's account and associated data (204). */
export async function deleteAccount(token?: string | null): Promise<void> {
  const res = await apiFetch("/auth/me", { method: "DELETE", token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression du compte (${res.status})`, res.status);
  }
}

// ---------------------------------------------------------------------------
// Admin dashboard (backend/api/routers/admin.py — ADMIN role required)
// ---------------------------------------------------------------------------

/** Readiness probe: lives at the server ROOT ("/ready"), not under "/api/v1". */
export interface ReadyResponse {
  status: string; // "ready" | "degraded" | "not_ready"
  checks: Record<string, unknown>;
}

export type AdminRole = "viewer" | "user" | "legal_expert" | "admin";

export interface AdminUserEntry {
  id: string;
  email: string;
  name: string;
  role: string;
  tier: string;
  is_active: boolean;
  created_at: string;
  today_tokens_in: number;
  today_tokens_out: number;
  today_requests: number;
}

export interface AdminUsersResponse {
  users: AdminUserEntry[];
}

export interface AdminUserPatch {
  role?: AdminRole;
}

export interface AdminUsageRow {
  user_id: string;
  email: string;
  tokens_in: number;
  tokens_out: number;
  requests: number;
}

export interface AdminUsageResponse {
  per_user: AdminUsageRow[];
  totals: Record<string, number>;
}

export interface ProvidersResponse {
  infra: Record<string, unknown>;
}

/** Store release announced to the mobile apps (data/mobile_release.json). */
export interface AppRelease {
  latest_version: string;
  release_notes: string;
  store_url_ios: string;
  store_url_android: string;
}

/** Editable release fields; empty store URLs fall back to the defaults. */
export interface AppReleaseUpdate {
  latest_version: string;
  release_notes: string;
  store_url_ios?: string;
  store_url_android?: string;
}

export type PromptSource = "search" | "chat" | "chat_stream" | "ws_chat";

export interface UserPromptRecord {
  id: number;
  user_id: string;
  email: string;
  prompt: string;
  source: PromptSource;
  session_id: string;
  created_at: string; // ISO 8601
  metadata: Record<string, unknown>;
}

export interface UserPromptsResponse {
  prompts: UserPromptRecord[];
  total: number;
  page: number;
  page_size: number;
}

export interface UserPromptsQuery {
  q?: string;
  source?: PromptSource;
  user_id?: string;
  from?: string; // YYYY-MM-DD
  to?: string; // YYYY-MM-DD
  page?: number;
  page_size?: number;
}

export interface FolderInfo {
  name: string;
  files: number;
}

export interface FoldersResponse {
  folders: FolderInfo[];
}

export interface FolderCreateResponse {
  name: string; // domain slug actually created
  created: boolean;
}

/** One legal-domain taxonomy entry (slug, French label, keyword stems). */
export interface DomainInfo {
  slug: string;
  label: string;
  keywords: string[];
}

export interface DomainsResponse {
  domains: DomainInfo[];
}

export interface MetadataSuggestion {
  document_name: string;
  authority: string;
  document_type: string;
  law_number: string;
  legal_domains: string[];
  publication_date: string;
  effective_date: string;
  government_body: string;
  url: string;
}

export interface MetadataSuggestionResponse {
  suggestion: MetadataSuggestion;
  available_domains: string[];
  domain_labels: Record<string, string>; // slug -> French display label
}

/** Editable ingestion metadata sent with the upload (empty fields omitted). */
export type DocumentMetadata = Record<string, string | string[]>;

export interface IngestionDocumentStatus {
  document_id: string;
  /** Display name from the latest ingestion record ("" when unknown). */
  document_name?: string;
  version: number;
  content_hash: string;
  article_count: number;
  /** Real chunk count in the vector store; null when the store is unavailable. */
  chunk_count?: number | null;
  /** Latest ingestion outcome ("ingested", "failed", "skipped_duplicate", ...). */
  last_status?: string;
  last_error?: string;
}

export interface IngestionStatusResponse {
  documents: IngestionDocumentStatus[];
  total_documents: number;
  store_updated_at?: string | null;
  failed_documents: Record<string, unknown>[];
  note?: string;
}

export interface EvaluationLatestResponse {
  path: string;
  generated_at?: string | null;
  dataset?: string | null;
  total_cases?: number | null;
  pass_rate?: number | null;
  report: Record<string, unknown>;
}

export interface EndpointStats {
  path: string;
  requests: number;
  errors: number;
  avg_latency_ms: number;
}

export interface UserRequestStats {
  user: string;
  requests: number;
}

export interface RetrievalAnalyticsResponse {
  total_requests: number;
  by_path: EndpointStats[];
  by_user: UserRequestStats[];
  note?: string;
}

export interface DocumentIngestResult {
  document_id: string;
  document_name: string;
  chunks_created: number;
  version: number;
  status: "indexed" | "failed" | "skipped_duplicate" | "deleted";
  detail: string;
}

export async function ready(): Promise<ReadyResponse> {
  // Root-level probe: apiBase() already points at the server root (either the
  // direct API URL or the "/backend-api" rewrite, both without "/api/v1").
  const res = await fetch(`${apiBase()}/ready`);
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    // not JSON
  }
  // /ready answers 200 with {status, checks} even when degraded (503 only in
  // strict infra mode, with the same body), so accept any parseable payload.
  if (body && typeof body === "object" && "checks" in body) {
    return body as ReadyResponse;
  }
  throw new ApiError(`Sonde de disponibilité indisponible (${res.status})`, res.status);
}

async function adminRequest<T>(
  path: string,
  init?: { method?: string; json?: unknown; form?: FormData },
): Promise<T> {
  const headers: Record<string, string> = {};
  let body: BodyInit | undefined;
  if (init?.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.json);
  } else if (init?.form) {
    // Let the browser set the multipart boundary.
    body = init.form;
  }
  const res = await apiFetch(`/admin${path}`, {
    method: init?.method,
    headers,
    body,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Requête admin échouée (${res.status})`, res.status);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const adminApi = {
  users: () => adminRequest<AdminUsersResponse>("/users"),
  patchUser: (id: string, body: AdminUserPatch) =>
    adminRequest<AdminUserEntry>(`/users/${encodeURIComponent(id)}`, {
      method: "PATCH",
      json: body,
    }),
  suspendUser: (id: string) =>
    adminRequest<AdminUserEntry>(`/users/${encodeURIComponent(id)}/suspend`, { method: "POST" }),
  reactivateUser: (id: string) =>
    adminRequest<AdminUserEntry>(`/users/${encodeURIComponent(id)}/reactivate`, { method: "POST" }),
  deleteUser: (id: string) =>
    adminRequest<void>(`/users/${encodeURIComponent(id)}`, { method: "DELETE" }),
  usage: (days = 30) => adminRequest<AdminUsageResponse>(`/usage?days=${days}`),
  providers: () => adminRequest<ProvidersResponse>("/providers"),
  appRelease: () => adminRequest<AppRelease>("/app-release"),
  updateAppRelease: (body: AppReleaseUpdate) =>
    adminRequest<AppRelease>("/app-release", { method: "PUT", json: body }),
  folders: () => adminRequest<FoldersResponse>("/documents/folders"),
  createFolder: (name: string) =>
    adminRequest<FolderCreateResponse>("/documents/folders", { method: "POST", json: { name } }),
  getDomains: () => adminRequest<DomainsResponse>("/domains"),
  createDomain: (body: { slug: string; label: string; keywords: string[] }) =>
    adminRequest<DomainInfo>("/domains", { method: "POST", json: body }),
  deleteDomain: (slug: string) =>
    adminRequest<DomainsResponse>(`/domains/${encodeURIComponent(slug)}`, { method: "DELETE" }),
  suggestMetadata: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return adminRequest<MetadataSuggestionResponse>("/documents/metadata-suggestion", {
      method: "POST",
      form,
    });
  },
  uploadDocument: (file: File, folder: string, metadata: DocumentMetadata) => {
    const form = new FormData();
    form.append("file", file);
    form.append("folder", folder);
    form.append("metadata", Object.keys(metadata).length > 0 ? JSON.stringify(metadata) : "");
    return adminRequest<DocumentIngestResult>("/documents/upload", { method: "POST", form });
  },
  deleteDocument: (id: string) =>
    adminRequest<DocumentIngestResult>(`/documents/${encodeURIComponent(id)}`, { method: "DELETE" }),
  ingestionStatus: () => adminRequest<IngestionStatusResponse>("/ingestion/status"),
  retrievalAnalytics: () => adminRequest<RetrievalAnalyticsResponse>("/retrieval/analytics"),
  evaluationLatest: () => adminRequest<EvaluationLatestResponse>("/evaluation/latest"),
  prompts: (query: UserPromptsQuery = {}) => {
    const params = new URLSearchParams();
    if (query.q) params.set("q", query.q);
    if (query.source) params.set("source", query.source);
    if (query.user_id) params.set("user_id", query.user_id);
    if (query.from) params.set("from", query.from);
    if (query.to) params.set("to", query.to);
    if (query.page !== undefined) params.set("page", String(query.page));
    if (query.page_size !== undefined) params.set("page_size", String(query.page_size));
    const qs = params.toString();
    return adminRequest<UserPromptsResponse>(`/prompts${qs ? `?${qs}` : ""}`);
  },
};

export function downloadBlob(blob: Blob, filename: string) {
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------------------
// Legal intelligence: case memory, reasoning chains, citator / Cite Check,
// lawyer case-prep and citizen defense tools (backend/legal_intel/*).
// ---------------------------------------------------------------------------

export type FactStatus = "etabli" | "allegue" | "conteste" | "hypothese";
export type FactOrigin = "auto" | "user" | "chat" | "llm";
export type RiskLevel = "favorable" | "equilibre" | "defavorable" | "incertain";

export interface LegalReasoningIssue {
  title: string;
  legal_question: string;
  rule_indices: number[];
  rules_summary: string;
  subsumption: string;
  opposing_argument: string;
  rebuttal: string;
  risk_level: RiskLevel;
  risk_note: string;
  missing_facts: string[];
}

export interface LegalReasoningChain {
  method: string;
  qualification: string;
  competence_and_burden: string;
  hierarchy_notes: string[];
  issues: LegalReasoningIssue[];
  gaps: string[];
  next_steps: string[];
  evidence_labels: string[];
  source: "llm" | "heuristic" | string;
}

export interface CaseParty {
  id: string;
  name: string;
  role: string;
  notes: string;
}

export interface CaseFact {
  id: string;
  text: string;
  status: FactStatus;
  origin: FactOrigin;
  source_doc_id: string;
  source_doc_name: string;
  source_quote: string;
  created_at: string;
}

export interface TimelineEvent {
  id: string;
  date_iso?: string | null;
  date_label: string;
  description: string;
  source_doc_id: string;
  source_doc_name: string;
  source_quote: string;
  status: FactStatus;
  origin: FactOrigin;
  significance: string;
}

export interface CaseDeadline {
  id: string;
  label: string;
  due_date?: string | null;
  start_date?: string | null;
  duration_value?: number | null;
  duration_unit?: string | null;
  source_text: string;
  source_doc_id: string;
  source_doc_name: string;
  source_quote: string;
  status: string;
  days_left?: number | null;
  method: string;
  origin: FactOrigin;
  notes: string;
}

export interface CaseIssue {
  id: string;
  title: string;
  our_position: string;
  opposing_position: string;
  legal_basis: string[];
}

export interface EvidenceInventoryItem {
  doc_id: string;
  name: string;
  category: string;
  category_label: string;
  char_count: number;
  date_range_label: string;
  what_it_may_prove: string;
}

export interface CaseConflict {
  id: string;
  topic: string;
  doc_a_name: string;
  quote_a: string;
  doc_b_name: string;
  quote_b: string;
  note: string;
}

export interface CaseMemory {
  folder_id: string;
  user_id: string;
  title: string;
  perspective: string;
  parties: CaseParty[];
  facts: CaseFact[];
  chronology: TimelineEvent[];
  deadlines: CaseDeadline[];
  issues: CaseIssue[];
  evidence_index: EvidenceInventoryItem[];
  conflicts: CaseConflict[];
  open_questions: string[];
  strategy_notes: string[];
  document_fingerprint: string;
  extraction_stats: Record<string, unknown>;
  version: number;
  updated_at: string;
}

export type CiteSignal = "green" | "amber" | "red";

export interface CiteCheckItem {
  id: string;
  raw_mention: string;
  reference_text: string;
  document_hint: string;
  article?: string | null;
  law_number?: string | null;
  quoted_text?: string | null;
  verdict: string;
  signal: CiteSignal;
  severity: "ok" | "warning" | "error";
  summary: string;
  details: string[];
  resolved_document_name: string;
  resolved_law_number: string;
  source_status: string;
  source_url?: string | null;
  publication_date?: string | null;
  source_excerpt: string;
  quote_match_ratio?: number | null;
  related_instruments: { kind: string; label: string; url?: string; law_number?: string; date?: string }[];
}

export interface CiteCheckReport {
  total: number;
  counts: Record<string, number>;
  overall_signal: CiteSignal;
  overall_summary: string;
  items: CiteCheckItem[];
  disclaimer: string;
}

export interface AuthorityTreatmentReport {
  reference: string;
  article?: string | null;
  found: boolean;
  document_name: string;
  law_number: string;
  status: string;
  publication_date?: string | null;
  effective_date?: string | null;
  source_url?: string | null;
  summary: string;
  amending_instruments: { kind: string; label: string; url?: string }[];
  repealing_instruments: { kind: string; label: string; url?: string }[];
  related_versions: Record<string, unknown>[];
  related_provisions: { label: string; excerpt: string; url?: string | null }[];
  related_case_law: { label: string; excerpt: string; url?: string | null; publication_date?: string | null }[];
}

export interface ArgumentItem {
  text: string;
  evidence_indices: number[];
  support_level: SupportLevel;
  sources: string[];
}

export interface ArgumentBranch {
  id: string;
  title: string;
  legal_question: string;
  our_arguments: ArgumentItem[];
  opposing_arguments: ArgumentItem[];
  rebuttals: ArgumentItem[];
  risk_level: RiskLevel;
  risk_factors: string[];
  missing_evidence: string[];
  authorities: {
    index: number;
    label: string;
    chunk_id: string;
    article?: string | null;
    law_number?: string | null;
    url?: string | null;
    authority: string;
    excerpt: string;
  }[];
}

export interface ArgumentTreeResult {
  folder_id: string;
  perspective: string;
  strategy_summary: string;
  branches: ArgumentBranch[];
  negotiation_options: string[];
  generated_by: string;
}

export interface MatrixEvidenceItem {
  doc_id: string;
  doc_name: string;
  quote: string;
  note: string;
}

export interface EvidenceMatrixRow {
  id: string;
  fact_to_prove: string;
  legal_issue: string;
  burden_party: string;
  supporting_items: MatrixEvidenceItem[];
  contradicting_items: MatrixEvidenceItem[];
  strength: "forte" | "moyenne" | "faible" | "aucune";
  gap_note: string;
}

export interface EvidenceMatrixResult {
  folder_id: string;
  rows: EvidenceMatrixRow[];
  summary: string;
}

export interface HearingKit {
  folder_id: string;
  headline: string;
  in_plain_words: string;
  what_judge_decides: string;
  my_key_points: { point: string; why: string; citation_index?: number | null }[];
  pieces_to_bring: { doc_id: string; name: string; category_label: string; why: string; bring_original: boolean }[];
  expected_attacks: { attack: string; calm_answer: string }[];
  judge_questions: { question: string; preparation_advice: string; facts_to_recall: string[] }[];
  conduct_rules: string[];
  urgent_deadlines: CaseDeadline[];
  glossary: { term: string; meaning: string }[];
  authorities: { index: number; label: string; url?: string | null; excerpt: string; article?: string | null }[];
  generated_by: string;
}

export interface DocumentTriage {
  doc_id: string;
  doc_name: string;
  doc_kind: string;
  doc_kind_label: string;
  headline: string;
  what_it_means: string;
  obligations: string[];
  deadlines: CaseDeadline[];
  risks_if_ignored: { text: string; citation_index?: number | null; support_level: SupportLevel }[];
  action_plan: { step: number; action: string; detail: string; urgency: string }[];
  questions_to_clarify: string[];
  authorities: { index: number; label: string; url?: string | null; excerpt: string }[];
  generated_by: string;
}

export interface SimulationFeedback {
  coherence_score: number;
  strengths: string[];
  risks: string[];
  fact_conflicts: string[];
  stronger_phrasing: string;
}

export interface SimulationTurnResult {
  session_id: string;
  role: "juge" | "partie_adverse";
  question: string;
  feedback_on_previous?: SimulationFeedback | null;
  turn_index: number;
  done: boolean;
}

export interface DeadlineCalculation {
  kind: string;
  value: string | number;
  unit: string;
  verified: boolean;
  explanation: string;
}

async function postJson<T>(path: string, body: unknown, token?: string | null, fallbackError = "Erreur serveur"): Promise<T> {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(body ?? {}),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `${fallbackError} (${res.status})`, res.status);
  }
  return (await res.json()) as T;
}

async function pollFolderJob<T>(folderId: string, jobId: string, token?: string | null): Promise<T> {
  return pollAnalysisJob<T>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/analyze/jobs/${encodeURIComponent(jobId)}`,
    token,
  );
}

export const PERSPECTIVE_OPTIONS: { value: string; label: string }[] = [
  { value: "indetermine", label: "Non précisé" },
  { value: "demandeur", label: "Demandeur (celui qui saisit le juge)" },
  { value: "defendeur", label: "Défendeur (celui que l'on poursuit)" },
  { value: "salarie", label: "Salarié(e)" },
  { value: "employeur", label: "Employeur" },
  { value: "prevenu", label: "Prévenu(e) (poursuivi pénalement)" },
  { value: "partie_civile", label: "Partie civile (victime)" },
  { value: "creancier", label: "Créancier (à qui l'on doit)" },
  { value: "debiteur", label: "Débiteur (celui qui doit)" },
  { value: "bailleur", label: "Bailleur (propriétaire)" },
  { value: "locataire", label: "Locataire" },
];

export function perspectiveLabel(key: string): string {
  return PERSPECTIVE_OPTIONS.find((p) => p.value === key)?.label ?? key;
}

export async function getFolderMemory(folderId: string, token?: string | null): Promise<CaseMemory> {
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(folderId)}/memory`, { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de la mémoire du dossier (${res.status})`, res.status);
  }
  return (await res.json()) as CaseMemory;
}

export async function refreshFolderMemory(folderId: string, token?: string | null): Promise<CaseMemory> {
  const jobId = await startAnalysisJob(
    `/dossiers/folders/${encodeURIComponent(folderId)}/memory/refresh/jobs`,
    {},
    token,
  );
  return pollFolderJob<CaseMemory>(folderId, jobId, token);
}

export async function patchFolderMemory(
  folderId: string,
  patch: { perspective?: string; strategy_notes?: string[]; open_questions?: string[] },
  token?: string | null,
): Promise<CaseMemory> {
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(folderId)}/memory`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Impossible de modifier la mémoire (${res.status})`, res.status);
  }
  return (await res.json()) as CaseMemory;
}

export type MemoryItemPayload = {
  kind: "fact" | "chronology" | "deadline" | "issue" | "party";
  text?: string;
  status?: string;
  source_doc_id?: string;
  source_quote?: string;
  date_iso?: string;
  date_label?: string;
  description?: string;
  label?: string;
  due_date?: string;
  start_date?: string;
  duration_value?: number;
  duration_unit?: string;
  title?: string;
  our_position?: string;
  opposing_position?: string;
  legal_basis?: string[];
  name?: string;
  role?: string;
  notes?: string;
};

export async function addFolderMemoryItem(
  folderId: string,
  item: MemoryItemPayload,
  token?: string | null,
): Promise<CaseMemory> {
  return postJson<CaseMemory>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/memory/items`,
    item,
    token,
    "Impossible d'ajouter cet élément",
  );
}

export async function deleteFolderMemoryItem(
  folderId: string,
  kind: "fact" | "chronology" | "deadline" | "issue" | "party",
  itemId: string,
  token?: string | null,
): Promise<CaseMemory> {
  const res = await apiFetch(
    `/dossiers/folders/${encodeURIComponent(folderId)}/memory/items/${kind}/${encodeURIComponent(itemId)}`,
    { method: "DELETE", token },
  );
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Suppression impossible (${res.status})`, res.status);
  }
  return (await res.json()) as CaseMemory;
}

export async function generateFolderStrategy(
  folderId: string,
  perspective: string,
  token?: string | null,
): Promise<ArgumentTreeResult> {
  const jobId = await startAnalysisJob(
    `/dossiers/folders/${encodeURIComponent(folderId)}/strategy/jobs`,
    { perspective },
    token,
  );
  return pollFolderJob<ArgumentTreeResult>(folderId, jobId, token);
}

export async function getFolderEvidenceMatrix(
  folderId: string,
  token?: string | null,
): Promise<EvidenceMatrixResult> {
  return postJson<EvidenceMatrixResult>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/evidence-matrix`,
    {},
    token,
    "Impossible de construire la matrice de preuves",
  );
}

export async function generateFolderHearingKit(
  folderId: string,
  token?: string | null,
): Promise<HearingKit> {
  const jobId = await startAnalysisJob(
    `/dossiers/folders/${encodeURIComponent(folderId)}/hearing-kit/jobs`,
    {},
    token,
  );
  return pollFolderJob<HearingKit>(folderId, jobId, token);
}

export async function triageFolderDocument(
  folderId: string,
  payload: { dossier_id?: string; text?: string; doc_name?: string },
  token?: string | null,
): Promise<DocumentTriage> {
  const jobId = await startAnalysisJob(
    `/dossiers/folders/${encodeURIComponent(folderId)}/triage/jobs`,
    payload,
    token,
  );
  return pollFolderJob<DocumentTriage>(folderId, jobId, token);
}

export async function citeCheckText(
  text: string,
  token?: string | null,
  scenarioDate?: string | null,
  folderId?: string | null,
): Promise<CiteCheckReport> {
  const path = folderId
    ? `/dossiers/folders/${encodeURIComponent(folderId)}/cite-check`
    : "/legal-intel/cite-check";
  return postJson<CiteCheckReport>(
    path,
    { text, ...(scenarioDate ? { scenario_date: scenarioDate } : {}) },
    token,
    "La vérification des citations a échoué",
  );
}

export async function queryCitator(
  reference: string,
  article?: string | null,
  token?: string | null,
): Promise<AuthorityTreatmentReport> {
  return postJson<AuthorityTreatmentReport>(
    "/legal-intel/citator",
    { reference, article: article || null },
    token,
    "Recherche citator impossible",
  );
}

export async function triagePastedText(
  text: string,
  docName: string,
  token?: string | null,
): Promise<DocumentTriage> {
  return postJson<DocumentTriage>(
    "/legal-intel/triage",
    { text, doc_name: docName || "Document reçu" },
    token,
    "L'analyse de ce document a échoué",
  );
}

export async function calculateDeadline(
  startDate: string,
  duration: number,
  unit: "days" | "weeks" | "months",
  token?: string | null,
): Promise<DeadlineCalculation> {
  return postJson<DeadlineCalculation>(
    "/legal-intel/deadlines/calculate",
    { start_date: startDate, duration, unit },
    token,
    "Calcul d'échéance impossible",
  );
}

export async function startHearingSimulation(
  folderId: string,
  role: "juge" | "partie_adverse",
  token?: string | null,
): Promise<SimulationTurnResult> {
  return postJson<SimulationTurnResult>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/simulation/start`,
    { role },
    token,
    "Impossible de démarrer la simulation",
  );
}

export async function sendHearingSimulationTurn(
  folderId: string,
  sessionId: string,
  answer: string,
  token?: string | null,
): Promise<SimulationTurnResult> {
  return postJson<SimulationTurnResult>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/simulation/turn`,
    { session_id: sessionId, answer },
    token,
    "Échec de l'échange de simulation",
  );
}

export async function deleteSingleMemory(id: string, token?: string | null): Promise<void> {
  const res = await apiFetch(`/auth/me/memories/${encodeURIComponent(id)}`, {
    method: "DELETE",
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Suppression du souvenir impossible (${res.status})`, res.status);
  }
}
