"""Application settings (12-factor: everything via env vars, prefix LEGAL_AI_)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Dependency names /ready reports on; ``strict_critical_components`` is
#: validated against this set so a typo fails fast at boot instead of
#: silently never matching a check.
KNOWN_INFRA_COMPONENTS = frozenset(
    {
        "milvus",
        "postgres",
        "database_probe",
        "vector_store_probe",
        "cache_probe",
        "redis",
        "llm",
        "embeddings",
        "user_store",
        "memory_store",
        "legal_graph",
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEGAL_AI_",
        # ``.env.dev`` is loaded after ``.env`` so local overrides (Milvus Lite
        # URI, ./data dir, dev LLM) win over the docker/production defaults.
        env_file=[".env", ".env.dev"],
        env_file_encoding="utf-8",
        extra="ignore",
        # Settings fields prefixed ``model_`` would otherwise trip pydantic's
        # protected-namespace warning.
        protected_namespaces=(),
    )

    # --- application ---
    env: str = "development"
    # When true, index data/legal_docs in the background at every boot.
    # Idempotent (content-hash versioning skips unchanged docs) and guarded
    # against multi-worker double-runs via a lock file in the data dir.
    ingest_on_startup: bool = False
    # Poll the freshness registry (RSS/ETag) for new/changed official texts.
    # Events land in data/freshness_events.jsonl (see backend.ingestion.freshness).
    freshness_check_enabled: bool = False
    freshness_interval_hours: float = 24.0
    # Push freshness events to registered mobile devices (Expo Push API).
    # Android production builds additionally need FCM credentials in EAS.
    push_notifications_enabled: bool = False
    app_name: str = "Yawoto"
    app_version: str = "0.1.0"
    secret_key: str = "change-me-in-production"
    data_dir: Path = Path("./data")
    log_level: str = "INFO"
    audit_log_cap: int = 1000

    # --- chat providers (afrikia | openrouter) and test-only mock ------------
    # provider: afrikia | openrouter | mock. Role models default to the
    # constants in core.llm and can be overridden per role below.
    llm_provider: str = "mock"
    llm_api_key: str = ""
    llm_api_base: str = ""
    llm_temperature: float = 0.1
    llm_max_tokens: int = 4096
    llm_timeout_seconds: float = 180.0
    # Per-role chat model overrides (empty = keep the core.llm constant for
    # that role). Production uses them to point roles at OpenRouter models
    # (e.g. LEGAL_AI_LLM_MODEL_SYNTHESIS=deepseek/deepseek-v4-flash) while
    # local development keeps the Afrikia constants.
    llm_model_router: str = ""
    llm_model_classification: str = ""
    llm_model_planner: str = ""
    llm_model_analysis: str = ""
    llm_model_synthesis: str = ""
    # Optional JSON remapping the per-tier role models of core.llm.TIER_ROLE_MODELS,
    # e.g. {"cabinet": {"synthesis": "deepseek/deepseek-v4-pro"}}.
    llm_tier_models_json: str = ""
    # AI-credit enforcement: None = automatic (on for the OpenRouter provider,
    # off elsewhere); true/false forces the behaviour explicitly.
    credits_enabled: Optional[bool] = None
    # Bearer key for the private Afrikia provider. Set as plain AFRIKIA_API_KEY
    # (no LEGAL_AI_ prefix) in .env; chat and embeddings fall back to it when
    # the more specific keys above are empty.
    afrikia_api_key: str = Field(default="", validation_alias="AFRIKIA_API_KEY")
    # Bearer key for OpenRouter. Used by chat when llm_provider="openrouter"
    # and by embedding adapters whose model id carries the "openrouter/" prefix.
    openrouter_api_key: str = ""
    # Optional legacy JSON used only for per-tier rate-limit and daily-quota
    # overrides. Provider and model entries in this document are ignored.
    tier_catalog_json: str = ""
    # --- token metering / quotas / answer cache -------------------------------
    answer_cache_enabled: bool = True
    answer_cache_semantic_threshold: float = 0.98  # cosine floor for near-duplicate hits; legal questions differing by one fact must not share answers
    answer_cache_max_index: int = 200  # semantic index size (most recent entries)
    embedding_model: str = "text-embedding-3-small"
    embedding_dimension: int = 384
    embedding_api_base: str = ""  # separate from llm_api_base for split providers
    embedding_api_key: str = ""
    # Batch ingestion: long gaps between calls let a pooled keep-alive connection
    # die silently at the tunnel; reusing it stalls the call until the (long)
    # timeout. True sends Connection: close — one fresh connection per batch.
    embedding_connection_close: bool = False
    # Optional upstream-provider pin for OpenRouter embedding calls, e.g.
    # "deepinfra". OpenRouter load-balances the embedding model across
    # upstreams with very different stability (some 502 on large batches,
    # others 429); pinning to a reliable one stops the flapping.
    embedding_upstream: str = ""

    # --- Milvus ---
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    # When set, takes precedence over host/port — e.g. a Milvus Lite file
    # path ("./data/milvus_lite.db") for local dev without a server.
    milvus_uri: str = ""
    milvus_collection: str = "legal_chunks"
    milvus_enabled: bool = False  # auto-fallback to in-memory store when False/unreachable
    milvus_connect_timeout_seconds: float = 15.0  # cold WSL/docker handshakes exceed 3s
    milvus_filter_overfetch: int = 4

    # --- Redis ---
    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = False
    cache_ttl_seconds: int = 3600
    retrieval_cache_ttl_seconds: int = 900  # short TTL so re-indexing is visible quickly

    # --- PostgreSQL (defaults to local SQLite for development) ---
    database_url: str = "sqlite+aiosqlite:///./data/legal_ai.db"

    # --- auth / security ---
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    jwt_refresh_expire_days: int = 30
    rate_limit_per_minute: int = 10_000  # dev: effectively unlimited; tighten at deployment
    rate_limit_per_second: int = 5  # per-user/IP per-second burst cap
    # Extra-strict bucket for the credential endpoints (login, registration,
    # password reset) — brute-force backstop on top of the global limiter.
    auth_rate_limit_per_minute: int = 5
    # Failed-login lockout: this many consecutive failures for one identifier
    # locks further attempts for ``auth_lockout_minutes``.
    auth_lockout_threshold: int = 10
    auth_lockout_minutes: int = 15
    # WebSocket chat: the HTTP rate-limit middleware never sees WS connections,
    # so the endpoint enforces its own per-user/IP window. Auth timeout bounds
    # how long an unauthenticated socket may linger before its first message.
    ws_rate_limit_per_minute: int = 10
    ws_auth_timeout_seconds: float = 10.0
    single_session_per_user: bool = True  # invalidate previous tokens on the same device
    # Comma-separated browser origins allowed to call the API directly (CORS).
    # Needed for real-time SSE: bypassing the Next.js /backend-api proxy with
    # NEXT_PUBLIC_API_URL requires the API to accept cross-origin requests.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Expose /docs, /redoc and /openapi.json outside development. Off by
    # default: the API is reachable directly from the internet (mobile apps)
    # and the schema should not be public in production.
    api_docs_enabled: bool = False
    # Public web app URL, used in outbound links (password reset emails).
    frontend_url: str = "http://localhost:3000"

    # --- outbound email (password reset links; disabled when smtp_host="") ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""  # defaults to smtp_username
    smtp_use_tls: bool = True

    # --- payments (Yengapay mobile-money aggregator) --------------------------
    # Merchant credentials from the Yengapay console (app.yengapay.com):
    # group = organisation id (Paramètres ⇒ Organisation), project id and API
    # key (Paramètres ⇒ Clés API), webhook secret (project settings). Empty
    # credentials disable checkout: /payments/intent answers 503 while
    # /payments/plans keeps serving prices for display.
    yengapay_api_key: str = ""
    yengapay_group_id: str = ""
    yengapay_project_id: str = ""
    yengapay_environment: str = "production"  # production | staging
    yengapay_webhook_secret: str = ""

    # --- scalability / high availability ---
    # None => resolved as (env == "production"); set explicitly to override.
    strict_infra: Optional[bool] = None
    web_workers: int = 1  # uvicorn workers (compose sets LEGAL_AI_WEB_WORKERS)

    # --- observability ---
    otel_endpoint: str = "http://localhost:4318"
    otel_enabled: bool = False
    # Bearer token required on GET /metrics. When empty, /metrics answers 404
    # in production (internal metrics must not be public) and stays open in
    # development.
    metrics_token: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3100"

    # --- Tuning (policy/tuning knobs; defaults preserve current behavior) ---
    # retry budgets (bounded loops, see docs/workflow.md "RETRY STRATEGY")
    max_retrieval_retries: int = 1
    max_reflection_iterations: int = 1
    # retrieval / ranking
    default_top_k: int = 10
    retrieval_fetch_k: int = 12  # candidates fetched per worker before fusion/rerank
    rerank_llm_enabled: bool = True  # LLM rescore blended into rerank (one extra call per retrieval branch)
    # Candidates entering the expensive rerank passes (dense re-embedding +
    # LLM rescore) per branch. The fused list is RRF-ordered, so truncation
    # keeps the likely-best candidates; uncapped reranking dominates query
    # latency on local GPU (every branch re-embeds every candidate).
    rerank_max_candidates: int = 12
    rrf_k: int = 60  # reciprocal-rank-fusion constant
    retrieval_similarity_floor: float = 0.45  # strong semantic match floor
    retrieval_weak_similarity_floor: float = 0.25
    retrieval_min_shared_tokens: int = 2
    # Domain filter (spec §18): when the query clearly maps to legal domains
    # (same taxonomy as ingestion's infer_legal_domains), off-domain chunks are
    # dropped before ranking; untagged chunks and the empty-match fallback are kept.
    retrieval_domain_filter_enabled: bool = True
    retrieval_cache_namespace: str = "retrieval:"
    dedup_jaccard_threshold: float = 0.9  # near-duplicate detection
    rerank_similarity_weight: float = 0.75
    rerank_confidence_weight: float = 0.25
    # --- reranker provider (spec §17/§47) ---
    # "heuristic" (default, fully offline) | "api" (cross-encoder endpoint:
    # BGE/Qwen/Cohere rerank via a Cohere-style /rerank API). "api" without
    # full credentials degrades to the heuristic reranker with a warning.
    reranker_provider: str = "heuristic"
    reranker_model: Optional[str] = None  # e.g. bge-reranker-v2-m3, rerank-multilingual-v3.0
    reranker_api_base: Optional[str] = None
    reranker_api_key: Optional[str] = None
    reranker_batch_size: int = 64
    reranker_timeout_seconds: float = 10.0
    # --- retrieval tuning knobs (promoted from hardcoded constants; every
    # default equals the previous literal, so behavior is unchanged) ---
    retrieval_dense_similarity_floor_cap: float = 0.45  # cap on retrieval_similarity_floor with a real dense embedder
    retrieval_discriminative_df_ratio: float = 0.2  # max candidate-set doc-frequency share for a "discriminative" term
    rerank_llm_excerpt_chars: int = 300  # chars of each chunk shown in the LLM rescore prompt
    # Only the top-k heuristic candidates get the LLM rescore (the most
    # expensive per-branch stage on a local GPU); the tail keeps its
    # heuristic score. 0 disables the rescore without touching
    # rerank_llm_enabled semantics.
    rerank_llm_top_k: int = 4  # candidates shown to the LLM rescore (8 diluted the specific provision with off-topic chunks: pass rate dropped 5% -> 2%)
    rerank_llm_timeout_seconds: float = 6.0
    rerank_llm_blend_weight: float = 0.5  # weight of the LLM rescore in the final rerank blend
    reranker_max_retries: int = 1  # extra attempts after the first API rerank failure
    graph_expansion_score: float = 0.01  # retrieval score stamped on graph-expansion candidates
    graph_expansion_sources: int = 8  # top-ranked chunks whose graph edges are followed
    graph_expansion_limit: int = 8  # hard cap on candidates appended by graph expansion
    temporal_score_unknown: float = 0.3  # "current" intent score when status/dates are unknown
    temporal_score_repealed_before_date: float = 0.1  # "historical" score when repealed before the scenario date
    temporal_score_unconfirmed: float = 0.5  # "historical" score when applicability cannot be confirmed
    search_web_hit_score: float = 0.5  # initial retrieval_score for official-source web hits
    milvus_connect_attempts: int = 3  # Milvus connection attempts before in-memory fallback
    milvus_connect_backoff_seconds: float = 1.0  # backoff sleep multiplier (x attempt number)
    embedding_batch_size: int = 200  # texts per embedding API call (NVIDIA via OpenRouter caps at 256)
    # Concurrent embedding calls per document: sequential batches made a big
    # document take ~40 min on a ~37s-per-call upstream; 4 keeps it in minutes.
    embedding_concurrency: int = 4
    # Char budget per embedding API call: dense French OCR and digit soup run
    # above 1 token/char, so a pure count-based batch can overflow the model's
    # 8192-token context. (4000 + one 1400-char child) × ~1.3 stays below it.
    embedding_batch_max_chars: int = 4000
    ranking_relevance_weight: float = 0.55
    ranking_authority_weight: float = 0.30
    ranking_confidence_weight: float = 0.15
    # Temporal component blended into the evidence ranking only when the plan's
    # temporal_intent is "current"/"historical"; intent "any" skips it, so the
    # legacy relevance/authority/confidence behavior is unchanged (spec §10).
    ranking_temporal_weight: float = 0.15
    planner_aux_top_k: int = 5  # top_k for auxiliary (gov/regulation/case-law/news) tasks
    search_timeout_seconds: float = 8.0  # per-request web-source fetch timeout
    search_max_results_per_source: int = 5
    search_max_content_chars: int = 1200  # per-chunk content cap from web sources
    # confidence / escalation
    confidence_threshold: float = 0.55  # below this the answer carries a low-confidence warning
    human_review_threshold: float = 0.50  # below this, escalate to a human legal expert
    min_evidence_score: float = 0.05  # evidence weaker than this is ignored by ranking
    coverage_retry_threshold: float = 0.6  # below this the coverage auditor requests re-retrieval
    # agents / guardrails
    context_max_turns: int = 10  # conversation window (turns) loaded into context
    memory_recall_limit: int = 5
    # Evidence selection is per sub-question: each retrieval branch keeps its
    # best chunks (score >= min_evidence_score), capped at this many — no
    # global cap, so one sub-question cannot starve the others of evidence.
    answer_max_evidence_per_subquestion: int = 3
    input_max_chars: int = 8000  # user queries longer than this is truncated
    input_max_words: int = 200  # user queries longer than this are rejected (HTTP 400)
    evidence_injection_screening: bool = True  # scan retrieved chunks for embedded instructions before prompting
    # --- chat streaming / run bounds ---
    chat_heartbeat_seconds: float = 10.0  # SSE keepalive frame interval
    chat_run_timeout_seconds: float = 280.0  # hard cap per run; the nginx chat locations allow 620s, so deploys can raise this up to 600s via env
    # tools
    sandbox_timeout_seconds: float = 5.0
    currency_tool_timeout_seconds: float = 5.0

    # --- uploads ---
    # Per-role upload caps, enforced by the API with HTTP 413. The admin cap
    # must stay <= nginx's client_max_body_size (100m) or nginx rejects first.
    max_upload_bytes_admin: int = 100 * 1024 * 1024
    max_upload_bytes_user: int = 25 * 1024 * 1024
    # Chat attachments (documents, images, audio): 10 MB per file, at most
    # ``chat_attachment_max_files`` per message, rows expire after the TTL.
    chat_attachment_max_bytes: int = 10 * 1024 * 1024
    chat_attachment_max_files: int = 3
    chat_attachment_ttl_hours: int = 24
    # Upload content security (backend.core.upload_security): magic-byte
    # sniffing and the executable-signature blocklist are always on; the ZIP
    # bounds defuse docx/xlsx decompression bombs before python-docx/openpyxl
    # ever parse the archive.
    upload_zip_max_members: int = 10_000
    upload_zip_max_ratio: float = 100.0  # uncompressed:compressed per archive
    upload_zip_max_uncompressed_bytes: int = 512 * 1024 * 1024
    # User-facing document parsing caps (chat attachments + dossiers). Corpus
    # ingestion keeps its own (unbounded) settings — long legal texts must
    # reindex fully; user uploads are short-lived prompts, not the corpus.
    attachment_pdf_max_pages: int = 200
    attachment_ocr_max_pages: int = 25  # OCR'd pages per uploaded PDF max
    # Public share links (POST /share): per-user cap so the feature cannot be
    # abused as unbounded anonymous hosting.
    share_max_per_user: int = 100
    # Hard ceiling for one OCR batch subprocess (replaces the unbounded
    # 30s-per-page growth, which let a small crafted PDF pin a CPU for hours).
    ocr_max_timeout_seconds: int = 600
    # ClamAV malware scanning of uploads (clamd INSTREAM). Off by default so
    # dev runs without the sidecar; enable with the clamav compose service.
    # Fail-closed in production: an unreachable scanner rejects the upload
    # rather than letting an unscanned file through.
    upload_av_enabled: bool = False
    upload_av_fail_closed: Optional[bool] = None  # None => is_production
    clamav_host: str = "clamav"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 60.0
    # Audio transcription model served through OpenRouter (input_audio chat
    # completions). Only used when llm_provider="openrouter". Voxtral Small:
    # Google models (the previous default, gemini-2.5-flash) are restricted on
    # our OpenRouter account for now.
    stt_model: str = "mistralai/voxtral-small-24b-2507"

    # --- chunking / ingestion ---
    # Legal docs use boundary-based parents (whole articles) with alinéa-based
    # children; ``chunk_parent_size`` only applies to the unstructured
    # ``parent_child`` fallback, and ``chunk_child_size`` caps child length.
    # 1400 chars lets most articles fit in a single child, so the retrieval
    # unit is the whole article; parents stay the net for longer articles.
    chunk_parent_size: int = 2000
    chunk_child_size: int = 1400
    chunk_overlap: int = 100
    chunk_max_size: int = 2000
    text_cleaning_min_pages_for_header: int = 3
    text_cleaning_header_min_frequency: float = 0.6
    ingestion_html_timeout_seconds: float = 30.0
    ingestion_freshness_timeout_seconds: float = 20.0
    pdf_parser_max_pages: int = 50
    # --- OCR (scanned PDFs) ---
    # Provider: "tesseract" (default, stable on ARM64/x86_64) or "paddleocr".
    # Tesseract uses the system tesseract binary + pytesseract; PaddleOCR uses
    # the PaddleX/PaddleOCR engine. Both are import-guarded, so ingestion works
    # even when the chosen stack is missing — scanned pages simply stay
    # unrecovered instead of failing the loader.
    ocr_provider: str = "tesseract"
    ocr_enabled: bool = True
    ocr_lang: str = "fra"  # Tesseract language pack; PaddleOCR maps "fr" internally
    # PaddleOCR/PaddleX model cache (PADDLE_PDX_CACHE_HOME); None = data_dir/"ocr_models".
    ocr_models_dir: Optional[Path] = None
    ocr_max_pages: int = 0  # per-document OCR page cap; 0 = no cap (all pages, batched)
    # Pages per OCR subprocess: bounds per-run memory and contains the damage
    # of a crash/timeout to one batch instead of the whole document.
    ocr_batch_pages: int = 25
    # Rendering DPI for scanned pages: 200 keeps printed legal text readable
    # for OCR while using ~2.25x less image memory than 300 dpi.
    ocr_render_dpi: int = 200
    # Thread-pool cap for the OCR child process (OMP/MKL): unbounded pools
    # spike RAM hard enough to trigger the host OOM killer on loaded hosts.
    ocr_cpu_threads: int = 4
    # Base budget (seconds) for one OCR batch subprocess; the effective
    # timeout adds 30 s per page on top of this.
    ocr_subprocess_timeout_seconds: int = 120
    # Model directory names under <ocr_models_dir>/official_models used as
    # explicit local paths (offline deployments); must match the pinned
    # paddleocr release's default det/rec models for ocr_lang.
    ocr_det_model_name: str = "PP-OCRv5_mobile_det"  # mobile: server_det OOMs on small hosts
    ocr_rec_model_name: str = "latin_PP-OCRv5_mobile_rec"
    # Broken embedded text layers (bad OCR baked into the source PDF): pages
    # whose text scores below ocr_bad_layer_min_score (trigram coverage, see
    # ingestion/text_quality.py) or with orphan "Article" headings are
    # re-OCR'd like scanned pages. 0.92 sits between the observed corpus
    # clusters (garbage < 0.90, clean pages >= 0.93).
    ocr_bad_layer_enabled: bool = True
    ocr_bad_layer_min_score: float = 0.92
    # Last-resort LLM classification at ingest: one completion, only when the
    # heuristics found neither legal domains nor authority (never runs on the
    # happy path for known documents, never with the mock provider).
    ingestion_llm_classification_enabled: bool = True
    # Persist the relational legal knowledge graph (backend/knowledge) at ingest
    # and let the graph retrieval worker use it; failures never block either path.
    legal_graph_enabled: bool = True

    # --- memory ---
    memory_age_full_penalty_days: float = 90.0
    memory_access_full_penalty_days: float = 30.0
    memory_max_records: int = 10000
    memory_min_importance: float = 0.1
    memory_summary_max_turns: int = 20
    memory_summary_max_len: int = 200

    # --- crawler ---
    crawler_max_pages: int = 20
    crawler_max_depth: int = 2
    crawler_delay_seconds: float = 1.0
    crawler_timeout_seconds: float = 20.0
    crawler_user_agent: str = "LegalAI-Burkina-Crawler/1.0 (+offline-first)"
    search_user_agent: str = "LegalAI-BurkinaFaso/1.0 (official-source retriever)"

    # --- externalized jurisdictional data files (additive; offline-first) ---
    # All default to None = load the bundled files under data/ (with embedded
    # fallbacks on missing/corrupt files, always with a structured warning).
    # Set a filesystem path to adapt the platform to another jurisdiction.
    terminology_path: Optional[str] = None  # lexicon JSON for backend/planner/terminology.py (default data/terminology.json)
    decomposition_path: Optional[str] = None  # issue taxonomy JSON for backend/planner/decomposition.py (default data/decomposition.json)
    # Single JSON with search_registry / crawler_allowed_domains /
    # freshness_registry / document_titles sections (default data/legal_sources.json).
    legal_sources_path: Optional[str] = None
    # Comma-separated extra domains merged into the crawler allowlist at crawl time.
    crawler_extra_allowed_domains: str = ""
    # Standalone {filename: display title} JSON; overrides the document_titles
    # section of the legal-sources file when set.
    document_titles_path: Optional[str] = None
    # Domain-keyword taxonomy JSON for ingestion classification
    # ({"version": 1, "domains": {slug: [unaccented stems]}}; default
    # data/legal_domains.json; falls back to the embedded map when corrupt).
    legal_domains_path: Optional[str] = None
    # JSON with optional authority_weights / official_domains / legal_domains
    # keys, merged onto the backend.core.constants defaults (see load_* there).
    authority_config_path: Optional[str] = None
    # Legal rule store for backend/tools/legal_calculations.py (None = bundled legal_rules.json).
    legal_rules_path: Optional[str] = None

    # --- export ---
    # Heading of exported answer documents (PDF/Word/Markdown). The default
    # matches the long-standing hardcoded title.
    export_pdf_title: str = "Réponse juridique"

    # --- prompt overrides ---
    # Optional directory of prompt override files for the registry in
    # backend.core.prompts: `<NAME>.md` (or `.txt`) where NAME is a registry
    # key (e.g. PLANNER_SYSTEM.md). Missing files fall back to the built-in
    # defaults; unset (None) = built-ins only. Override contents are cached
    # per file and re-read when the file's mtime changes.
    prompts_dir: Optional[str] = None

    # --- strict-mode hardening & formerly env-only switches (additive) ---
    # Comma-separated infra components whose "degraded" status makes /ready
    # return 503 in strict mode (validated against KNOWN_INFRA_COMPONENTS).
    # cache/memory_store/legal_graph stay non-critical by default: their
    # fallbacks (in-memory cache, sqlite/in-memory memory, no-op graph) are
    # survivable per request and must not pull the API out of rotation.
    strict_critical_components: str = "milvus,postgres,database_probe,llm,embeddings,user_store"
    # Extra dev logins, "user:password:role,..." (same parsing as the legacy
    # LEGAL_AI_DEV_USERS env var, which pydantic maps onto this setting).
    dev_users: str = ""
    # Optional sandbox runtimes (off = local subprocess sandbox only); the
    # LEGAL_AI_E2B_ENABLED / LEGAL_AI_PYODIDE_ENABLED env vars map here.
    e2b_enabled: bool = False
    pyodide_enabled: bool = False

    @field_validator("strict_critical_components")
    @classmethod
    def _validate_strict_critical_components(cls, value: str) -> str:
        unknown = [
            name
            for name in (c.strip() for c in value.split(","))
            if name and name not in KNOWN_INFRA_COMPONENTS
        ]
        if unknown:
            raise ValueError(
                f"unknown strict critical component(s): {', '.join(unknown)} "
                f"(known: {', '.join(sorted(KNOWN_INFRA_COMPONENTS))})"
            )
        return value

    @property
    def strict_critical_list(self) -> list[str]:
        """Parsed ``strict_critical_components`` (empty names dropped)."""
        return [c.strip() for c in self.strict_critical_components.split(",") if c.strip()]

    # --- semantic guardrails (LLM Guard) ---
    guardrails_enabled: bool = True
    guardrails_input_scanners: str = "PromptInjection,Jailbreak,Toxicity,Secrets,Anonymize"
    guardrails_output_scanners: str = "Toxicity,Bias,MaliciousURLs,Deanonymize"
    guardrails_threshold: float = 0.75
    guardrails_pii_language: str = "en"

    # --- agent behavior knobs (planner / drafting / verification agents) ---
    # Defaults preserve the previous hardcoded behavior exactly.
    # planner agent
    planner_max_expansion_tasks: int = 3  # cap on terminology-expansion keyword tasks per plan
    planner_max_sub_question_tasks: int = 3  # cap on sub-question keyword tasks (doubles as retrieval branch budget: each branch is ~30-60s of embed/rerank time)
    # response generator / confidence
    answer_llm_timeout_seconds: float = 300.0
    # Legal answers must never be truncated. The provider caps reasoning
    # server-side at 1024 tokens (client-guide.md), so this budget is
    # effectively all answer. 16384 output tokens + the bounded evidence
    # prompt (~6-7k tokens) require the model server to expose ~24k+ context
    # per slot — set --ctx-size accordingly (32768 recommended).
    answer_max_tokens: int = 16384
    answer_max_excerpt_chars: int = 1000  # per-excerpt char cap; response_generator also hard-caps at 1000
    answer_child_preview_chars: int = 200  # child-chunk preview length inside a parent excerpt
    confidence_citation_weight: float = 0.6  # weight of citation accuracy in the aggregate confidence
    confidence_coverage_weight: float = 0.4  # weight of sub-question coverage in the aggregate confidence
    confidence_legal_support_weight: float = 0.2  # post-generation claim-support blend; 0 disables it
    confidence_unresolved_conflict_dampening: float = 0.85  # per-unresolved-conflict multiplier on the aggregate confidence
    confidence_conflict_max_dampenings: int = 3  # cap on the dampening exponent: heavily-conflicted answers decay to 0.85³, not toward zero
    confidence_reflection_gap_cap: float = 0.75  # confidence cap when reflection flags unanswered parts
    # Fast lane: simple FACTUAL/DEFINITION questions use the configured coverage
    # floor; high-impact RIGHTS/PROCEDURE questions require complete coverage.
    # Unresolved conflicts always take the full reasoning + reflection path.
    fast_lane_enabled: bool = True
    fast_lane_min_coverage: float = 0.5
    source_default_authority_weight: float = 0.15  # authority weight assumed for unknown authority levels
    retrieval_top_mean_count: int = 3  # top-N relevance scores averaged into retrieval confidence
    temporal_conflict_penalty: float = 0.5  # temporal confidence while conflicts are unresolved
    temporal_undated_penalty: float = 0.6  # temporal confidence for time-sensitive plans backed by undated sources
    # reasoning agent
    reasoning_max_excerpt_chars: int = 1200  # per-chunk char cap in the reasoning evidence digest
    # coverage auditor / claim verification
    coverage_term_min_length: int = 4  # min length of a discriminative coverage term
    coverage_term_match_ratio: float = 0.5  # fraction of a question's terms one text must carry to cover it
    claim_min_chars: int = 40  # sentences shorter than this are connectors, not standalone claims
    claim_direct_term_coverage: float = 0.7  # term-coverage bar for DIRECT support
    claim_indirect_term_coverage: float = 0.4  # term-coverage bar for INDIRECT support
    claim_contradiction_term_coverage: float = 0.6  # topical-overlap bar above which a number mismatch contradicts
    # LLM entailment refinement of claim support (claim_verification): re-grades
    # heuristic-supported claims against their cited excerpt to catch statements
    # the source does not explicitly establish (e.g. a provision applied to a
    # legal mechanism it does not govern). Skipped for the mock provider.
    # Off by default (latency/cost); enable per deployment when needed.
    claim_llm_refinement_enabled: bool = False
    claim_llm_refinement_max_claims: int = 15  # cap on claims refined per answer (cost bound)
    # conflict resolver / context agent
    conflict_prefix_chars: int = 80  # identical-content prefix length compared before declaring a contradiction
    context_buffer_limit: int = 20  # default window size of the load_conversation_buffer tool
    context_message_max_chars: int = 2000  # per-message char cap in the loaded conversation buffer
    context_assistant_max_chars: int = 400  # tighter cap for past ASSISTANT answers: a reminder, not a template to parrot
    reasoning_retry_max_evidence: int = 2  # reasoning's INSUFFICIENT retry is honored only with this many chunks or fewer (or low coverage)
    salvage_contradicted_claims_enabled: bool = True  # serve the verified remainder when only some claims contradict the sources

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def ocr_models_path(self) -> Path:
        """Effective OCR model cache directory (``ocr_models_dir`` or the default)."""
        return self.ocr_models_dir or (self.data_dir / "ocr_models")

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def strict_infra_enabled(self) -> bool:
        """Strict infrastructure mode: no silent fallbacks, /ready can 503.

        Defaults on in production, off elsewhere unless explicitly set.
        """
        if self.strict_infra is not None:
            return self.strict_infra
        return self.env == "production"

    def ensure_data_dir(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()
