# System Architecture

The system is a multi-agent legal research pipeline built on **LangGraph**.
A single user question flows through 19 nodes — safety checks, language
handling, query routing, planning, memory, retrieval, ranking, reasoning,
verification and generation — before an answer is returned. Right after the
input guardrail, a `language_gate` node translates non-French questions into
French (the corpus is French-only) and records the user's language so the
answer comes back in it; then a `query_router` node selects conversation,
stable general knowledge, or legal retrieval. Conversation and general-knowledge
routes skip retrieval; general answers are explicitly labeled as ungrounded.
For legal retrieval, the guiding constraint remains: **an answer may only
contain claims that trace to retrieved evidence**.

```mermaid
flowchart TB
    subgraph edge["Edge"]
        nginx[Nginx reverse proxy]
        api[FastAPI app<br/>REST / SSE / WebSocket]
        nginx --> api
    end

    subgraph graph["LangGraph pipeline (backend/workflows/graph.py)"]
        ig[input_guardrail] -->|allowed| lg[language_gate]
        ig -->|blocked| ref[refusal]
        lg --> qr[query_router]
        qr -->|direct/general| rg[response_generator]
        qr -->|retrieval| pl[planner]
        pl --> ca[context_agent]
        ca --> ma[memory_agent]
        ma --> fan{{"fan-out: one retrieval_branch per sub-question (parallel Send)"}}
        fan --> rm[retrieval_merge]
        rm --> cr[conflict_resolver]
        cr --> er[evidence_ranking]
        er --> cva[coverage_auditor]
        cva -->|coverage gap<br/>max 1 retry| fan
        cva --> ra[reasoning_agent]
        ra -->|needs evidence<br/>max 1 retry| fan
        ra --> rf[reflection]
        rf -->|retry retrieval<br/>max 1 iteration| fan
        rf --> rg[response_generator]
        rg -->|direct/general| fin[Final answer]
        rg --> clv[claim_verification]
        clv --> cv[citation_verification]
        cv --> fin
    end

    api --> graph

    subgraph retrieval["Retrieval & memory subsystems"]
        coord[RetrievalCoordinator]
        milvus[(Milvus vector store)]
        bm25[BM25 keyword index]
        web[Web / gov / case-law / news workers]
        memstore[MemoryStore<br/>MemGPT tiers]
        coord --> milvus
        coord --> bm25
        coord --> web
    end

    fan --> coord
    ma --> memstore
    ca --> memstore

    subgraph infra["Infrastructure"]
        redis[(Redis<br/>cache + session store)]
        pg[(PostgreSQL<br/>users, sessions, memory,<br/>documents, audit)]
    end

    memstore --> redis
    memstore --> pg

    subgraph obs["Observability"]
        prom[Prometheus]
        graf[Grafana]
        lf[Langfuse]
    end

    api -.metrics.-> prom
    prom --> graf
    api -.traces.-> lf
```

## Component responsibilities

| Component | Location | Responsibility |
|---|---|---|
| API | `backend/api/` | HTTP/SSE/WebSocket entry points, auth, request validation |
| Workflow graph | `backend/workflows/graph.py` | Compiles the `StateGraph`, wires nodes and conditional edges, provides `run_query` / `stream_query` |
| Agents | `backend/agents/` | One node per concern; each is `async def node(state, ctx) -> dict` |
| Planner | `backend/planner/agent.py` | Turns the question into a `RetrievalPlan` (LLM or deterministic heuristic) |
| Core | `backend/core/` | Shared models (`models.py`), constants, config, `AppContext` wiring, ports, LLM client, cache, embeddings |
| Retrieval | `backend/retrieval/` | Parallel workers, RRF fusion, dedup, rerank |
| Vector store | `backend/vectorstore/` | Milvus adapter with in-memory fallback (`VectorStoreProtocol`) |
| Memory | `backend/memory/` | Buffer, summaries, semantic memory, preferences (`MemoryStoreProtocol`); `personal_facts.py` writes quote-verified durable user facts after turns |
| Legal intelligence | `backend/legal_intel/` | Structured IRAC reasoning chains (`reasoning.py`), Cite Check & Citator (`citator.py`), persistent quote-verified case memory (`case_memory.py`), lawyer/citizen case-prep & hearing simulation (`case_prep.py`), pure grounding primitives (`grounding.py`) |
| Case-prep API | `backend/api/routers/case_prep.py` | Owner-scoped folder memory/strategy/matrix/kit/triage/simulation endpoints plus global `/legal-intel` Cite Check, Citator, triage and deadline calculator |
| Guardrails | `backend/guardrails/` | Prompt-injection/jailbreak detection, unsafe-advice checks |
| Ingestion | `backend/ingestion/` | Parse → clean → chunk → embed → index |
| Security | `backend/security/` | JWT, RBAC roles (`admin`, `legal_expert`, `user`, `viewer`), rate limiting |
| Observability | `backend/observability/` | Prometheus metrics, OpenTelemetry, Langfuse |
| Evaluation | `backend/evaluation/` | Golden dataset, quality metrics, runner |

## Design principles

### Ports and adapters

Agents never import infrastructure SDKs. They depend on the protocols in
`backend/core/ports.py` — `VectorStoreProtocol`, `RetrieverProtocol`,
`MemoryStoreProtocol`, `CacheProtocol`, `EmbeddingProvider` — and
`backend/core/context.py` wires concrete adapters into the `AppContext`
dataclass once per process. Every node receives the same `ctx`.

### Offline-first fallbacks

Every external dependency degrades to a working in-process substitute:

| Dependency | Fallback when unavailable |
|---|---|
| LLM provider | Deterministic `mock` provider + heuristic planners/templates |
| Milvus | In-memory vector store (`LEGAL_AI_MILVUS_ENABLED=false`) |
| Redis | Process-local TTL cache (`InMemoryCache`) |
| PostgreSQL | SQLite via `aiosqlite` (default `LEGAL_AI_DATABASE_URL`) |
| Temporal | Synchronous execution (`LEGAL_AI_TEMPORAL_ENABLED=false`) |

Node functions never raise on LLM or infrastructure failure; they fall back
to deterministic behavior and record the incident in `state["errors"]` and
`state["trace"]`. This is why the API and the test-suite boot with zero
credentials.

### Grounded answer policy

- For legal retrieval, the response generator writes **only** from numbered
  evidence excerpts and must cite every substantive statement with `[n]`.
- Stable general concepts can use the separate `GENERAL` route; those answers
  have no corpus citations and carry an explicit general-knowledge note.
- The citation verification agent rejects any citation that cannot be
  resolved to a real retrieved chunk; rejected citations are removed and
  recorded as warnings.
- With insufficient evidence, agents say so explicitly instead of guessing.
- Every retrieval answer also carries an auditable `LegalReasoningChain` in
  `answer.metadata["legal_reasoning"]` (qualification, per-issue `rule_indices`
  into `answer.evidence`, subsumption, opposing arguments & rebuttals,
  qualitative risk — never fake win percentages — hierarchy/lifecycle notes,
  gaps and next steps). `reasoning_agent` builds an LLM chain on non-mock
  providers and a heuristic one on mock; fast-lane answers and reasoning skips
  get a deterministic heuristic chain from `response_generator._parse_final`.
- Case-linked turns (`ChatRequest.folder_id`, owner-checked, cache bypassed)
  inject the folder's persistent `CaseMemory` and its documents as
  `UPLOADED_DOCUMENT` case-fact evidence, skip the fast lane, and absorb
  user-stated facts back into case memory (`status="allegue"`, `origin="chat"`).
  Case memory items extracted by an LLM are admitted only if `source_quote`
  verifies verbatim in a real document, and calendar deadlines are always
  recomputed by `compute_deadline`, never by LLM arithmetic.
- The answerability gate (`backend/agents/answerability.py`) detects declared
  non-answers in the draft: one corrective retry fires when the evidence
  actually covers the question; otherwise confidence is capped at 0.40 (flat
  refusal) or 0.54 (partial answer with a declared gap), and abstaining
  answers never enter the answer cache.
- A non-refused retrieval answer below `CONFIDENCE_THRESHOLD` (0.55) is
  replaced by the localized insufficient-information response; citations and
  evidence are cleared. Partial answers that declare a gap but still answer
  part of the question (`abstention_partial`) keep their body. Safety refusals
  take precedence, and direct/general routes do not use this
  retrieval-confidence fallback.

### Bounded retries

Retry budgets are **1** by default (`max_retrieval_retries`,
`max_reflection_iterations` in `backend/core/config.py`); the planner's
corrective JSON retry is a fixed single retry in
`LLMClient.complete_json`. There is no path that can loop indefinitely.

### Traceability

`GraphState` carries `trace` (human-readable step log), `errors`,
`EvidenceChunk` objects with full source metadata, and `ConflictReport`
records. `ChatResponse` returns the trace to the caller, so every answer can
be audited step by step.
