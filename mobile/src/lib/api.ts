// API client for the Yawoto backend — port of frontend/lib/api.ts.
// All endpoints live under `{apiUrl}/api/v1`; errors are `{"detail": "..."}`.
// Every request carries `X-Device-Id` (the backend binds mobile sessions to
// the device instead of the client IP).

import Constants from "expo-constants";
import { File } from "expo-file-system";
import { getDeviceId } from "./device";
import {
  clearRefreshToken,
  clearToken,
  getRefreshToken,
  getToken,
  getTokenUnchecked,
  setRefreshToken,
  setToken,
  tokenSecondsLeft,
} from "./storage";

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

export interface FinalAnswer {
  answer: string;
  citations: Citation[];
  evidence: EvidenceChunk[];
  confidence: number;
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
  folder_id?: string | null; // linked case folder (persistent case memory + docs)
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
export async function uploadChatAttachment(
  file: { uri: string; name: string; mimeType?: string },
  token?: string | null,
): Promise<ChatAttachment> {
  const form = new FormData();
  form.append("file", {
    uri: file.uri,
    name: file.name,
    type: file.mimeType ?? "application/octet-stream",
  } as unknown as Blob);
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
  /** "/api/v1/auth/me/avatar?v=…" when a photo is set, "" otherwise. */
  avatar_url?: string;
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

export interface RunStatus {
  running: boolean;
  node?: string | null;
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
  { id: "language_gate", label: "Détection de la langue" },
  { id: "query_router", label: "Analyse de la question" },
  { id: "planner", label: "Planificateur" },
  { id: "context_agent", label: "Agent de contexte" },
  { id: "memory_agent", label: "Agent mémoire" },
  { id: "retrieval_branch", label: "Recherches parallèles" },
  { id: "retrieval_merge", label: "Fusion des preuves" },
  { id: "conflict_resolver", label: "Résolution de conflits" },
  { id: "parent_expansion", label: "Enrichissement des passages" },
  { id: "evidence_ranking", label: "Classement des preuves" },
  { id: "coverage_auditor", label: "Audit de couverture" },
  { id: "reasoning_agent", label: "Raisonnement" },
  { id: "reflection_agent", label: "Réflexion" },
  { id: "response_generator", label: "Génération de la réponse" },
  { id: "claim_verification", label: "Vérification des affirmations" },
  { id: "citation_verification", label: "Vérification des citations" },
];

/** Friendly one-line descriptions of each pipeline step (from ChatWindow). */
export const STEP_LABELS: Record<string, string> = {
  input_guardrail: "Vérification des règles de sécurité…",
  refusal: "Vérification des limites…",
  language_gate: "Détection de la langue…",
  query_router: "Analyse de votre requête…",
  planner: "Planification de la recherche…",
  context_agent: "Analyse du contexte…",
  memory_agent: "Consultation de la mémoire…",
  retrieval_branch: "Recherche documentaire…",
  retrieval_merge: "Fusion des résultats…",
  conflict_resolver: "Résolution des conflits…",
  parent_expansion: "Enrichissement des passages…",
  evidence_ranking: "Classement des preuves…",
  coverage_auditor: "Vérification de la couverture…",
  reasoning_agent: "Raisonnement juridique…",
  reflection_agent: "Vérification interne…",
  response_generator: "Rédaction de la réponse…",
  claim_verification: "Vérification des affirmations…",
  citation_verification: "Vérification des citations…",
};

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------

const DEFAULT_API_URL = "https://api-yawoto.neobytech.net";

/**
 * API origin. `EXPO_PUBLIC_API_URL` (dev override, e.g. http://localhost:8000)
 * wins over the `extra.apiUrl` bundled in app.json.
 */
export function apiBase(): string {
  const env = (process.env as Record<string, string | undefined>).EXPO_PUBLIC_API_URL;
  if (env && env.trim().length > 0) {
    return env.replace(/\/+$/, "");
  }
  const extra = Constants.expoConfig?.extra as { apiUrl?: string } | undefined;
  if (extra?.apiUrl && extra.apiUrl.trim().length > 0) {
    return extra.apiUrl.replace(/\/+$/, "");
  }
  return DEFAULT_API_URL;
}

export function apiUrl(path: string): string {
  return `${apiBase()}/api/v1${path}`;
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function safeDetail(res: Response): Promise<string | null> {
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
// Token renewal (refresh-token flow via POST /auth/refresh)
// ---------------------------------------------------------------------------

// Renew the token when it has less than this many seconds left.
const REFRESH_THRESHOLD_S = 5 * 60;

let refreshInFlight: Promise<string | null> | null = null;

async function requestRefreshWithToken(refreshToken: string): Promise<string | null> {
  try {
    const res = await fetchWithTimeout(
      apiUrl("/auth/refresh"),
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Device-Id": await getDeviceId(),
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
      },
      REQUEST_TIMEOUT_MS,
    );
    if (!res.ok) {
      if (res.status === 401) {
        clearToken();
        clearRefreshToken();
      }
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
  try {
    const res = await fetchWithTimeout(
      apiUrl("/auth/refresh"),
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "X-Device-Id": await getDeviceId(),
        },
      },
      REQUEST_TIMEOUT_MS,
    );
    if (!res.ok) {
      if (res.status === 401) {
        clearToken();
        clearRefreshToken();
      }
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
  const token = getTokenUnchecked();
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

// ---------------------------------------------------------------------------
// Core fetch wrapper
// ---------------------------------------------------------------------------

// The production ingress is a Cloudflare tunnel whose edge connections
// occasionally stall (a hung request used to freeze the login flow for
// minutes). Cap every call and retry the safe ones once — a recovered tunnel
// answers the retry in ~2 s instead of the user staring at a spinner.
const REQUEST_TIMEOUT_MS = 25_000;

/** Drafting runs retrieval plus a full LLM enrichment pass — far beyond the
 * CRUD-sized default budget (the web app has no client-side cap at all). */
const DRAFT_TIMEOUT_MS = 120_000;

/** Paths safe to replay when the first attempt dies without a response:
 * GETs are read-only; token/refresh simply re-issue the same session. */
const RETRYABLE_POST_PATHS = ["/auth/token", "/auth/refresh"];

async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  if (init.signal) {
    // The caller drives its own deadline (e.g. transcription's 120 s budget).
    return fetch(url, init);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (err) {
    // Our own deadline fired: say so plainly instead of surfacing the raw
    // "Aborted" DOMException, which reads like a crashed request.
    if (controller.signal.aborted) {
      throw new ApiError("Le serveur met trop de temps à répondre. Réessayez.", 408);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

interface ApiFetchOptions extends RequestInit {
  token?: string | null;
  /** Overrides REQUEST_TIMEOUT_MS for slow endpoints (e.g. drafting). */
  timeoutMs?: number;
}

async function baseHeaders(token?: string | null): Promise<Record<string, string>> {
  const t = token ?? getToken();
  const headers: Record<string, string> = {
    "X-Device-Id": await getDeviceId(),
  };
  if (t) headers.Authorization = `Bearer ${t}`;
  return headers;
}

export async function apiFetch(path: string, options: ApiFetchOptions = {}): Promise<Response> {
  const { token, timeoutMs, ...fetchOptions } = options;
  const timeout = timeoutMs ?? REQUEST_TIMEOUT_MS;
  // Renew a soon-to-expire token before the request so a valid session never
  // dies mid-call (auth endpoints are excluded: they manage tokens directly).
  if (!path.startsWith("/auth/") && (token ?? getToken())) {
    await ensureFreshToken();
  }
  const headers: Record<string, string> = {
    ...(await baseHeaders(token)),
    ...((fetchOptions.headers as Record<string, string> | undefined) ?? {}),
  };
  const url = apiUrl(path);
  const method = (fetchOptions.method ?? "GET").toUpperCase();
  const retryable =
    method === "GET" || RETRYABLE_POST_PATHS.some((p) => path.startsWith(p));
  let res: Response;
  try {
    res = await fetchWithTimeout(url, { ...fetchOptions, headers }, timeout);
  } catch (firstErr) {
    if (!retryable) throw firstErr;
    // The tunnel hiccup killed the attempt before any response: replay once.
    res = await fetchWithTimeout(url, { ...fetchOptions, headers }, timeout);
  }

  // Try one silent refresh on 401, then replay the request. Only log out if
  // the refresh also fails.
  if (res.status === 401 && !path.startsWith("/auth/")) {
    const refreshed = await ensureFreshToken();
    if (refreshed) {
      const retryHeaders: Record<string, string> = {
        ...(await baseHeaders(token)),
        ...((fetchOptions.headers as Record<string, string> | undefined) ?? {}),
      };
      const retry = await fetchWithTimeout(
        url,
        { ...fetchOptions, headers: retryHeaders },
        timeout,
      );
      if (retry.status === 401) {
        clearToken();
        clearRefreshToken();
      }
      return retry;
    }
    clearToken();
    clearRefreshToken();
  }
  return res;
}

// ---------------------------------------------------------------------------
// Auth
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

/** End the server-side session (best effort — local state is cleared anyway). */
export async function logout(): Promise<void> {
  try {
    await apiFetch("/auth/logout", { method: "POST" });
  } catch {
    // Best effort.
  }
}

/**
 * Delete the account permanently. 204 on success; 403 when the user is the
 * last administrator of the workspace.
 */
export async function deleteAccount(): Promise<void> {
  const res = await apiFetch("/auth/me", { method: "DELETE" });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression du compte (${res.status})`, res.status);
  }
}

/** Always 202 — never reveals whether the identifier exists. */
export async function requestPasswordReset(identifier: string): Promise<void> {
  const res = await apiFetch("/auth/password-reset/request", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ identifier }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la demande (${res.status})`, res.status);
  }
}

export async function confirmPasswordReset(token: string, newPassword: string): Promise<void> {
  const res = await apiFetch("/auth/password-reset/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, new_password: newPassword }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(
      detail ?? "Lien de réinitialisation invalide ou expiré.",
      res.status,
    );
  }
}

// ---------------------------------------------------------------------------
// Account usage
// ---------------------------------------------------------------------------

export async function usageMe(token?: string | null): Promise<UsageResponse> {
  const res = await apiFetch("/usage/me", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de l'usage (${res.status})`, res.status);
  }
  return (await res.json()) as UsageResponse;
}

// ---------------------------------------------------------------------------
// Payments & subscriptions (backend/api/routers/payments.py)
//
// The app only renders what the backend serves: plans come from
// GET /payments/plans, checkout is the hosted Yengapay page returned by
// POST /payments/intent (opened in an in-app browser), and the outcome is
// polled on GET /payments/{id}/status.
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

/** Public plan catalog (no auth required). */
export async function listPlans(): Promise<PlansResponse> {
  const res = await apiFetch("/payments/plans");
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des offres (${res.status})`, res.status);
  }
  return (await res.json()) as PlansResponse;
}

/** Create one purchase and its hosted Yengapay checkout URL. */
export async function createPaymentIntent(tier: string): Promise<PaymentIntentResponse> {
  const res = await apiFetch("/payments/intent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tier }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Impossible d'initier le paiement (${res.status})`, res.status);
  }
  return (await res.json()) as PaymentIntentResponse;
}

/** The caller's purchase history, newest first. */
export async function myPayments(): Promise<PaymentRecord[]> {
  const res = await apiFetch("/payments/me");
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des paiements (${res.status})`, res.status);
  }
  return ((await res.json()) as { payments: PaymentRecord[] }).payments;
}

/** One purchase's status (owner-scoped), reconciled live by the backend. */
export async function paymentStatus(paymentId: string): Promise<PaymentStatusResponse> {
  const res = await apiFetch(`/payments/${encodeURIComponent(paymentId)}/status`);
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la vérification du paiement (${res.status})`, res.status);
  }
  return (await res.json()) as PaymentStatusResponse;
}

// ---------------------------------------------------------------------------
// Chat sessions
// ---------------------------------------------------------------------------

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
    // ApiError (not a plain Error) so callers can tell a real 404 (session
    // gone) from a transient failure worth retrying.
    throw new ApiError(detail ?? `Échec du chargement de la conversation (${res.status})`, res.status);
  }
  return (await res.json()) as ChatSessionDetail;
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
    throw new ApiError(
      detail ?? `Échec de la suppression de la conversation (${res.status})`,
      res.status,
    );
  }
}

// ---------------------------------------------------------------------------
// Chat
// ---------------------------------------------------------------------------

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
    await apiFetch("/chat/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      token,
      body: JSON.stringify({ session_id: sessionId }),
    });
  } catch {
    // Best effort: the local AbortController already stops the client side.
  }
}

// ---------------------------------------------------------------------------
// Profile editing (account page)
// ---------------------------------------------------------------------------

/** Update name/phone/email; the current password gates every change. */
export async function updateMe(
  payload: { current_password: string; name?: string; phone?: string; email?: string },
  token?: string | null,
): Promise<UserProfile> {
  const res = await apiFetch("/auth/me", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la mise à jour du profil (${res.status})`, res.status);
  }
  return (await res.json()) as UserProfile;
}

/** Change the account password after confirming the current one (204). */
export async function changePassword(
  currentPassword: string,
  newPassword: string,
  token?: string | null,
): Promise<void> {
  const res = await apiFetch("/auth/me/password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du changement de mot de passe (${res.status})`, res.status);
  }
}

/** Upload the profile photo; returns its cache-busting URL. */
export async function uploadAvatar(
  uri: string,
  token?: string | null,
): Promise<{ avatar_url: string }> {
  const form = new FormData();
  // expo/fetch FormData takes Blob-like parts; the expo-file-system File
  // carries the photo's real filename.
  form.append("file", new File(uri) as unknown as Blob);
  const res = await apiFetch("/auth/me/avatar", { method: "POST", body: form, token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'envoi de la photo (${res.status})`, res.status);
  }
  return (await res.json()) as { avatar_url: string };
}

// ---------------------------------------------------------------------------
// Drafting
// ---------------------------------------------------------------------------

export async function listDraftTemplates(token?: string | null): Promise<DraftTemplateList> {
  const res = await apiFetch("/draft/templates", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(
      detail ?? `Échec du chargement des modèles de documents (${res.status})`,
      res.status,
    );
  }
  return (await res.json()) as DraftTemplateList;
}

export async function createDraft(payload: DraftRequest, token?: string | null): Promise<DraftResponse> {
  const res = await apiFetch("/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
    timeoutMs: DRAFT_TIMEOUT_MS,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la génération du document (${res.status})`, res.status);
  }
  return (await res.json()) as DraftResponse;
}

// ---------------------------------------------------------------------------
// Export (binary payloads)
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

async function exportRequest(path: string, payload: ExportRequest): Promise<ArrayBuffer> {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'export (${res.status})`, res.status);
  }
  return res.arrayBuffer();
}

export function exportAnswer(format: ExportFormat, payload: ExportRequest): Promise<ArrayBuffer> {
  return exportRequest(`/export/${format}`, payload);
}

export function exportMarkdown(payload: ExportRequest): Promise<ArrayBuffer> {
  return exportRequest("/export/md", payload);
}

/**
 * Export a generated draft by wrapping it in the FinalAnswer shape the
 * export endpoints expect, then reusing the standard export calls.
 */
export function exportDraft(
  draft: DraftResponse,
  format: ExportFormat | "md",
): Promise<ArrayBuffer> {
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
  return format === "md" ? exportMarkdown(payload) : exportAnswer(format, payload);
}

// ---------------------------------------------------------------------------
// Corpus browser (sources / articles / search)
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
  /** First ~120 chars of the article text. */
  preview: string;
}

export interface SourceContentBlock {
  page: number | null;
  text: string;
}

/** Full text of a document in reading order (GET /sources/{id}/content). */
export interface SourceContent {
  document_id: string;
  structured: boolean;
  blocks: SourceContentBlock[];
}

/** One chunk returned by the article lookup endpoint (backend ArticleChunk). */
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
  authority: AuthorityLevel | string;
  metadata: Record<string, unknown>;
}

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

/** Every indexed document, for the corpus browser. */
export async function listSources(token?: string | null): Promise<SourceListItem[]> {
  const res = await apiFetch("/sources", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des sources (${res.status})`, res.status);
  }
  return (await res.json()) as SourceListItem[];
}

// ---------------------------------------------------------------------------
// Démarches administratives (service-public.gov.bf life-event guides + catalog)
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

export interface ProceduresResponse {
  guides: ProcedureGuide[];
  total_procedures: number;
  themes: ThemeGroup[];
}

export async function listProcedures(token?: string | null): Promise<ProceduresResponse> {
  const res = await apiFetch("/procedures", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des démarches (${res.status})`, res.status);
  }
  return (await res.json()) as ProceduresResponse;
}

/** Transcribe one audio file to text via the backend's cloud STT model. */
export async function transcribeAudioFile(
  file: { uri: string },
  token?: string | null,
): Promise<string> {
  const form = new FormData();
  form.append("file", new File(file.uri) as unknown as Blob);
  const res = await apiFetch("/stt/transcribe", { method: "POST", token, body: form, timeoutMs: 125_000 });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la transcription (${res.status})`, res.status);
  }
  const body = (await res.json()) as { transcript: string };
  return body.transcript;
}

/** Article index of one document (number, section, short preview). */
export async function listArticles(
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

/** Full text of a document in reading order (parent chunks only). */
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

/** Full text of one article (all its chunks, in document order). */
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
    throw new ApiError(detail ?? `Échec du chargement de l'article (${res.status})`, res.status);
  }
  return (await res.json()) as ArticleLookupResponse;
}

/** Hybrid (vector + keyword) retrieval over the corpus — evidence chunks. */
export async function searchEvidence(
  q: string,
  topK = 12,
  token?: string | null,
): Promise<SearchResponse> {
  const res = await apiFetch(
    `/search?q=${encodeURIComponent(q)}&top_k=${encodeURIComponent(String(topK))}`,
    { token },
  );
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la recherche (${res.status})`, res.status);
  }
  return (await res.json()) as SearchResponse;
}

// ---------------------------------------------------------------------------
// Freshness feed ("Nouveautés")
// ---------------------------------------------------------------------------

export interface FreshnessEvent {
  source_name: string;
  url: string;
  kind: string;
  /** ISO datetime. */
  detected_at: string;
  detail: string;
  metadata: Record<string, unknown>;
}

/** Newest-first detected changes on the official sources. */
export async function listFreshnessEvents(
  limit = 20,
  token?: string | null,
): Promise<FreshnessEvent[]> {
  const res = await apiFetch(`/freshness/events?limit=${encodeURIComponent(String(limit))}`, {
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des nouveautés (${res.status})`, res.status);
  }
  return (await res.json()) as FreshnessEvent[];
}

// ---------------------------------------------------------------------------
// Bookmarks (saved answer snapshots)
// ---------------------------------------------------------------------------

export interface Bookmark {
  id: string;
  query: string;
  answer: string;
  confidence: number;
  session_id: string;
  created_at: string;
}

export interface BookmarkPayload {
  query: string;
  answer: string;
  confidence: number;
  session_id: string;
}

export async function addBookmark(
  payload: BookmarkPayload,
  token?: string | null,
): Promise<Bookmark> {
  const res = await apiFetch("/bookmarks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'enregistrement (${res.status})`, res.status);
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

export async function deleteBookmark(id: string, token?: string | null): Promise<void> {
  const res = await apiFetch(`/bookmarks/${encodeURIComponent(id)}`, {
    method: "DELETE",
    token,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la suppression (${res.status})`, res.status);
  }
}

// ---------------------------------------------------------------------------
// Share (public read-only answer links)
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

/** Local file descriptor for the upload (expo-document-picker asset shape). */
export interface DossierUploadFile {
  uri: string;
  name: string;
  mimeType?: string;
}

/** Upload one personal document (PDF/TXT/MD/DOCX) and extract its text. */
export async function uploadDossier(
  file: DossierUploadFile,
  title: string,
  token?: string | null,
  folderId?: string,
): Promise<Dossier> {
  const form = new FormData();
  form.append("file", {
    uri: file.uri,
    name: file.name,
    type: file.mimeType ?? "application/octet-stream",
  } as unknown as Blob);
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

// --- Async analysis jobs ---------------------------------------------------
// The blocking analyze endpoints held one request open for the whole
// analysis (minutes) and hit the Cloudflare tunnel's 100 s first-byte limit
// (524) — and a locked phone killed the answer with the socket. The job
// variants return immediately and the result is polled: short requests,
// and the job keeps running server-side while the app is suspended.

/** Poll cadence, same as the web client. */
const ANALYSIS_JOB_POLL_MS = 4_000;
/** Overall cap; the backend job status lives ~1 h, the analysis itself is
 * capped server-side well below this. */
const ANALYSIS_JOB_CAP_MS = 12 * 60 * 1000;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

interface AnalysisJobStatus {
  status: "running" | "done" | "failed";
  result?: unknown;
  error?: string | null;
}

async function pollAnalysisJob<T>(url: string, token?: string | null): Promise<T> {
  const start = Date.now();
  for (;;) {
    await sleep(ANALYSIS_JOB_POLL_MS);
    let res: Response;
    try {
      res = await apiFetch(url, { token });
    } catch (err) {
      // Network drop or suspended app: the job keeps running server-side,
      // the next tick picks the result up. Give up only past the cap.
      if (Date.now() - start > ANALYSIS_JOB_CAP_MS) {
        throw err instanceof Error ? err : new Error("L'analyse a été interrompue.");
      }
      continue;
    }
    if (res.status === 404) {
      const detail = await safeDetail(res);
      throw new ApiError(detail ?? "Analyse introuvable ou expirée.", 404);
    }
    if (!res.ok) {
      if (Date.now() - start > ANALYSIS_JOB_CAP_MS) {
        const detail = await safeDetail(res);
        throw new ApiError(detail ?? `Échec de l'analyse (${res.status})`, res.status);
      }
      continue; // transient 5xx: keep polling
    }
    const body = (await res.json()) as AnalysisJobStatus;
    if (body.status === "done") return body.result as T;
    if (body.status === "failed") {
      throw new ApiError(body.error ?? "Échec de l'analyse.", 500);
    }
    if (Date.now() - start > ANALYSIS_JOB_CAP_MS) {
      throw new ApiError("L'analyse a dépassé le délai maximal. Réessayez.", 504);
    }
  }
}

/** Ask one question grounded exclusively on the dossier's text. */
export async function analyzeDossier(
  id: string,
  question: string,
  token?: string | null,
): Promise<DossierAnalysis> {
  const res = await apiFetch(`/dossiers/${encodeURIComponent(id)}/analyze/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ question }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'analyse (${res.status})`, res.status);
  }
  const { job_id } = (await res.json()) as { job_id: string };
  return pollAnalysisJob<DossierAnalysis>(
    `/dossiers/${encodeURIComponent(id)}/analyze/jobs/${encodeURIComponent(job_id)}`,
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
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(id)}/analyze/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ question, mode }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de l'analyse (${res.status})`, res.status);
  }
  const { job_id } = (await res.json()) as { job_id: string };
  return pollAnalysisJob<FolderAnalysis>(
    `/dossiers/folders/${encodeURIComponent(id)}/analyze/jobs/${encodeURIComponent(job_id)}`,
    token,
  );
}

// ---------------------------------------------------------------------------

export interface SharePayload {
  query: string;
  answer: string;
  citations: Citation[];
  confidence: number;
}

export interface ShareLink {
  token: string;
  /** "/partage/<token>" — the public page path on the web app. */
  url_path: string;
}

export async function createShare(
  payload: SharePayload,
  token?: string | null,
): Promise<ShareLink> {
  const res = await apiFetch("/share", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec de la création du lien (${res.status})`, res.status);
  }
  return (await res.json()) as ShareLink;
}

// ---------------------------------------------------------------------------
// Preferences
// ---------------------------------------------------------------------------

export type Preferences = Record<string, unknown>;

export async function getPreferences(token?: string | null): Promise<Preferences> {
  const res = await apiFetch("/auth/me/preferences", { token });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement des préférences (${res.status})`, res.status);
  }
  const data = (await res.json()) as { preferences?: Preferences };
  return data.preferences ?? {};
}

export async function putPreferences(
  preferences: Preferences,
  token?: string | null,
): Promise<Preferences> {
  const res = await apiFetch("/auth/me/preferences", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify({ preferences }),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(
      detail ?? `Échec de l'enregistrement des préférences (${res.status})`,
      res.status,
    );
  }
  const data = (await res.json()) as { preferences?: Preferences };
  return data.preferences ?? {};
}

// ---------------------------------------------------------------------------
// Legal intelligence: case memory, case prep, reasoning chain, cite check
// (backend/legal_intel/* + routers/case_prep.py)
// ---------------------------------------------------------------------------

export type FactStatus = "etabli" | "allegue" | "conteste" | "hypothese";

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
  origin: string;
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
  origin: string;
  significance: string;
}

export interface CaseDeadline {
  id: string;
  label: string;
  due_date?: string | null;
  start_date?: string | null;
  duration_value?: number | null;
  duration_unit?: string | null;
  source_doc_id?: string;
  source_doc_name: string;
  source_quote: string;
  status: string;
  days_left?: number | null;
  method: string;
  notes: string;
}

export interface CaseMemory {
  folder_id: string;
  title: string;
  perspective: string;
  parties: CaseParty[];
  facts: CaseFact[];
  chronology: TimelineEvent[];
  deadlines: CaseDeadline[];
  open_questions: string[];
  conflicts: { id: string; topic: string; quote_a: string; doc_a_name: string; quote_b: string; doc_b_name: string; note: string }[];
  strategy_notes: string[];
  extraction_stats: Record<string, unknown>;
  updated_at: string;
}

export interface LegalReasoningIssue {
  title: string;
  legal_question: string;
  rule_indices: number[];
  rules_summary: string;
  subsumption: string;
  opposing_argument: string;
  rebuttal: string;
  risk_level: string;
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
  source: string;
}

export interface HearingKit {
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
  authorities: { index: number; label: string; url?: string | null; excerpt: string }[];
}

export interface DocumentTriage {
  doc_name: string;
  doc_kind_label: string;
  headline: string;
  what_it_means: string;
  obligations: string[];
  deadlines: CaseDeadline[];
  risks_if_ignored: { text: string; citation_index?: number | null }[];
  action_plan: { step: number; action: string; detail: string; urgency: string }[];
  questions_to_clarify: string[];
  authorities: { index: number; label: string; url?: string | null; excerpt: string }[];
}

export interface CiteCheckItem {
  id: string;
  reference_text: string;
  verdict: string;
  signal: "green" | "amber" | "red";
  summary: string;
  details: string[];
  resolved_document_name: string;
  source_url?: string | null;
  source_excerpt: string;
}

export interface CiteCheckReport {
  total: number;
  counts: Record<string, number>;
  overall_signal: "green" | "amber" | "red";
  overall_summary: string;
  items: CiteCheckItem[];
  disclaimer: string;
}

async function postJsonMobile<T>(path: string, body: unknown, token?: string | null, timeoutMs = 60_000): Promise<T> {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    timeoutMs,
    body: JSON.stringify(body ?? {}),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Erreur serveur (${res.status})`, res.status);
  }
  return (await res.json()) as T;
}

async function startFolderJob<T>(folderId: string, subPath: string, body: unknown, token?: string | null): Promise<T> {
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(folderId)}/${subPath}/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    token,
    body: JSON.stringify(body ?? {}),
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Impossible de lancer l'analyse (${res.status})`, res.status);
  }
  const { job_id } = (await res.json()) as { job_id: string };
  return pollAnalysisJob<T>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/analyze/jobs/${encodeURIComponent(job_id)}`,
    token,
  );
}

export const MOBILE_PERSPECTIVES: { value: string; label: string }[] = [
  { value: "indetermine", label: "Non précisé" },
  { value: "demandeur", label: "Demandeur" },
  { value: "defendeur", label: "Défendeur" },
  { value: "salarie", label: "Salarié(e)" },
  { value: "employeur", label: "Employeur" },
  { value: "prevenu", label: "Prévenu(e)" },
  { value: "partie_civile", label: "Partie civile" },
  { value: "locataire", label: "Locataire" },
  { value: "bailleur", label: "Bailleur" },
  { value: "creancier", label: "Créancier" },
  { value: "debiteur", label: "Débiteur" },
];

export function perspectiveLabelShort(key: string): string {
  return MOBILE_PERSPECTIVES.find((p) => p.value === key)?.label ?? key;
}

export async function getFolderMemory(folderId: string, token?: string | null): Promise<CaseMemory> {
  const res = await apiFetch(`/dossiers/folders/${encodeURIComponent(folderId)}/memory`, {
    token,
    timeoutMs: 60_000,
  });
  if (!res.ok) {
    const detail = await safeDetail(res);
    throw new ApiError(detail ?? `Échec du chargement de la mémoire (${res.status})`, res.status);
  }
  return (await res.json()) as CaseMemory;
}

export async function refreshFolderMemoryJob(folderId: string, token?: string | null): Promise<CaseMemory> {
  return startFolderJob<CaseMemory>(folderId, "memory/refresh", {}, token);
}

export async function patchFolderMemory(
  folderId: string,
  patch: { perspective?: string },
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
    throw new ApiError(detail ?? `Modification impossible (${res.status})`, res.status);
  }
  return (await res.json()) as CaseMemory;
}

export async function addFolderMemoryItem(
  folderId: string,
  item: Record<string, unknown>,
  token?: string | null,
): Promise<CaseMemory> {
  return postJsonMobile<CaseMemory>(
    `/dossiers/folders/${encodeURIComponent(folderId)}/memory/items`,
    item,
    token,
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

export async function generateFolderHearingKitMobile(folderId: string, token?: string | null): Promise<HearingKit> {
  return startFolderJob<HearingKit>(folderId, "hearing-kit", {}, token);
}

export async function triageFolderDocumentMobile(
  folderId: string,
  payload: { dossier_id?: string; text?: string; doc_name?: string },
  token?: string | null,
): Promise<DocumentTriage> {
  return startFolderJob<DocumentTriage>(folderId, "triage", payload, token);
}

export async function citeCheckTextMobile(text: string, token?: string | null): Promise<CiteCheckReport> {
  return postJsonMobile<CiteCheckReport>(
    "/legal-intel/cite-check",
    { text },
    token,
    60_000,
  );
}

export async function calculateDeadlineMobile(
  startDate: string,
  duration: number,
  unit: "days" | "weeks" | "months",
  token?: string | null,
): Promise<{ value: string | number; explanation: string }> {
  return postJsonMobile<{ value: string | number; explanation: string }>(
    "/legal-intel/deadlines/calculate",
    { start_date: startDate, duration, unit },
    token,
  );
}
