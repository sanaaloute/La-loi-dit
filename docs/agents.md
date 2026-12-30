# Agents

The pipeline is a LangGraph `StateGraph` (see
[workflow.md](workflow.md) for the full graph). Every node has the signature
`async def node(state: GraphState, ctx: AppContext) -> dict` and returns
only the state keys it updates. Nodes never raise on LLM/infrastructure
failure — they degrade to deterministic behavior and append to
`errors`/`trace`.

```mermaid
flowchart LR
    q[User query] --> ig[input_guardrail]
    ig -->|allowed| lg[language_gate]
    ig -->|blocked| ref[refusal]
    lg --> qr[query_router]
    qr -->|direct/general/clarify| rg[response_generator]
    qr -->|retrieval| pl[planner]
    pl --> ca[context_agent]
    ca --> ma[memory_agent]
    ma --> fan{{"fan-out: parallel retrieval_branch per sub-question"}}
    fan --> rm[retrieval_merge]
    rm --> cr[conflict_resolver]
    cr --> pe[parent_expansion]
    pe --> er[evidence_ranking]
    er --> cva[coverage_auditor]
    cva -.->|needs_more_retrieval, retry ≤ 1| fan
    cva -->|fast lane: simple coverage ≥ 0.5; RIGHTS/PROCEDURE coverage = 1.0| rg
    cva --> ra[reasoning_agent]
    ra --> rf[reflection]
    ra -.->|needs_more_retrieval, retry ≤ 1| fan
    rf -.->|should_retry_retrieval, iteration ≤ 1| fan
    rf --> rg
    rg --> clv[claim_verification]
    rg -->|direct/general/clarify routes| a
    clv --> cv[citation_verification]
    cv --> a[Final answer]
    ref --> a
```

The `output_guardrail` agent (below) is intentionally **not wired into the
graph** anymore — as the last step it blocked the answer too often. The node
list above is the exact compiled pipeline.

## Fixed role models

Local development LLM calls use the private Afrikia provider (OpenAI-compatible,
bearer key `AFRIKIA_API_KEY`; base URL `https://afrikia.neobytech.net/v1`, or
the local gateway `http://127.0.0.1:4010/v1` when the backend runs on the same
machine as the provider). Production uses OpenRouter
(`LEGAL_AI_LLM_PROVIDER=openrouter`): per-tier role lineups come from
`TIER_ROLE_MODELS` in `backend/core/llm.py` — currently **DeepSeek v4 Flash for
every role on every tier**, because OpenAI/Google/Anthropic models are
restricted on our OpenRouter account (Claude returns as the Cabinet synthesis
once the restriction lifts). The Afrikia lineup below stays the dev default,
with server-fixed assignments per role — models are
placed on their measured strengths, not uniformly:
**Nemotron 3 Nano** (`nemotron-3-nano`) for reasoning/reflection (analysis
role) and all user-facing synthesis, with reasoning ON — its
`reasoning_content` streams live to the chat UI and the provider caps it
server-side at 1024 tokens, so the answer budget is effectively all answer;
**Qwen 2.5 7B** (`qwen2.5-7b`) for language gate, context/memory, claim
refinement, LLM rerank scoring (classification role) and retrieval planning
(no reasoning support);
**gemma4-e4b** for query routing only (router role). Reasoning is enabled for
both reasoning models (gemma4-e4b, nemotron-3-nano): their `reasoning_content`
streams live to the chat UI for every agent that produces it.
An earlier pin of analysis/synthesis to qwen2.5-7b (nemotron stalled during
synthesis in the 2026-10-25 benchmark) was reverted once the provider added
the server-side reasoning cap; `scripts/benchmark_role_models.py` validates
the assignment.
Users cannot select models, and environment role overrides or runtime catalog
changes cannot replace these assignments. There is no external chat failover;
the daily token ceiling and anti-abuse rate limits still cover all role calls, and
monthly AI credits cap usage per subscription tier. The
`mock` provider is reserved for deterministic tests/development.

`ROLE_MODEL_CONFIGS` (`backend/core/llm.py`) is the single source for model IDs
and role defaults: role-specific token and temperature limits — 0.0 for
classification, 0.3 for planning, and a near-deterministic 0.2 for analysis
and synthesis (higher temperatures made the model drift: repeating
conversation history and varying legal statements between runs). Analysis is
capped at 120 seconds and 8,192 tokens per call; synthesis keeps the larger
answer budget (16,384 tokens, so full case analyses are never truncated; this
requires a model-server context of ~24k+ tokens per slot, 32,768 recommended). The
public model catalog derives its IDs from the same constants.

Embeddings, OCR, semantic guardrails, and cross-encoder
reranking are separate capabilities, not alternative chat role models.

## input_guardrail (`backend/agents/input_guardrail.py`)

First line of defense. Delegates to
`backend.guardrails.input_guard.check_input` to detect prompt injection,
jailbreaks, sensitive-info leaks, role hijacking and tool abuse. Produces a
`GuardrailResult` (`allowed`, `flags`, `reasons`, optional
`sanitized_query`). A blocked query routes to `refusal`; a sanitized query
replaces the original in state.

## language_gate (`backend/agents/language_gate.py`)

The corpus is French-only, so a query in another language cannot retrieve
anything. The gate detects the query language (cheap French heuristic first —
no LLM call for French) and translates non-French queries into French via the
`classification`-role LLM (`QUERY_TRANSLATE_SYSTEM`). The French text replaces
`state["query"]` for the whole downstream pipeline, the user's wording is kept
in `original_query` (shown to the response generator and persisted in history),
and `language` carries the detected code so the answer comes back in the
user's language. Fail-safe: any LLM error or unparseable output leaves the
original query untouched.

## planner (`backend/planner/agent.py`)

Converts the raw question into a `RetrievalPlan`: sub-questions, typed
`SearchTask`s (`vector`, `keyword`, `government`, `regulation`, `case_law`,
`news`, …), matched legal domains, retrieval language (French) and response
language. With a real LLM provider it uses one structured `complete` call and
validates the returned JSON (including fenced JSON); on any failure — and with
the `mock` provider — it uses `heuristic_plan`, a keyword-driven deterministic
planner that can never hallucinate. Tool-transcript output is also rejected and
falls back to that deterministic plan. Also extracts an optional `scenario_date`
for legal timeline reasoning. Independently of which path produced the plan,
the curated issue decomposition (`deterministic_decompose`, including FACTUAL
questions — "Quel est le délai de…" is the dominant real-world shape) is merged
in as a floor: broad questions always get issue-phrased keyword searches, not
just their raw keywords.

## context_agent (`backend/agents/context_agent.py`)

Loads the conversation window from the memory store
(`load_buffer(session_id, limit=20)`, i.e. the last 10 turns) so answers
stay coherent across long conversations, server restarts and workflow
interruptions. Past ASSISTANT answers are truncated much harder than user
turns (`context_assistant_max_chars` ≈ 400 vs `context_message_max_chars`
2000): they are orientation context, not a template to parrot — full-length
prior answers in the prompt caused in-session answer contamination. Prompt
consumers (reasoning_agent, response_generator) place the history block LAST,
after the question and the evidence, in a "do not repeat" frame.

## memory_agent (`backend/agents/memory_agent.py`)

MemGPT-style recall: pulls up to 5 relevant long-term semantic memories and
summaries (`ctx.memory.recall(user_id, query)`) plus the user's preferences
(`get_preferences`). These shape retrieval and the tone/language of the
answer. `format_memory_sections` distinguishes durable user-stated facts
(`kind="semantic"`, never presented as proven by a document) from session
summaries. After a turn completes, `backend/memory/personal_facts.py`
(`extract_and_store_user_facts`, called from `run_query` and SSE persistence)
writes new, non-duplicate durable facts explicitly stated by the user
(every candidate verified verbatim against the user's own message), and
`/auth/me/memories` supports individual and full deletion.

When a chat turn carries `folder_id` (`chat.py::_attach_case_context`, owner-checked
and cache-bypassed), `state["case_id"]` and `state["case_memory_text"]` are set
and the folder's documents enter `state["evidence"]` as `UPLOADED_DOCUMENT`
case facts; `case_memory` (`backend/legal_intel/case_memory.py`) persists per
folder in the `case_memories` table and absorbs user-stated case facts as
`status="allegue"`, `origin="chat"` after the answer completes.

## retrieval_branch / retrieval_merge (`backend/agents/retrieval_node.py`)

Retrieval is fanned out with LangGraph `Send`: **one `retrieval_branch` node
per decomposed sub-question**, all running in parallel. Each branch runs its
own vector + keyword search (plus any planned auxiliary task for its
sub-question) through `ctx.retriever` (`RetrievalCoordinator`) and writes to
the additive `branch_evidence` / `branch_trace` channels (plain state channels
cannot be written concurrently). `retrieval_merge` then fuses all branches,
deduplicates by `chunk_id`, merges with evidence already in state (retry
passes accumulate), and increments `retrieval_retries` on bounded retry
passes.

## conflict_resolver (`backend/agents/conflict_resolver.py`)

Detects chunks that disagree about the same article of the same code.
Resolution order (from the spec): (1) prefer the official government source
by authority weight, (2) prefer the latest law/amendment by publication and
effective dates, (3) for a scenario date, prefer the version in force at
that date. Each decision is recorded as a `ConflictReport` with a human-
readable `reason`; conflicts that cannot be resolved (`resolved=false`) are
surfaced in the answer instead of being guessed away.

## evidence_ranking (`backend/agents/evidence_ranking.py`)

Scores every chunk with one formula
(`0.55 × relevance + 0.30 × authority + 0.15 × confidence`, where relevance
is `max(rerank_score, retrieval_score)` and authority comes from
`AUTHORITY_WEIGHTS`). Chunks below `MIN_EVIDENCE_SCORE` (0.05) are dropped.
Output: `ranked_evidence`.

## reasoning_agent (`backend/agents/reasoning_agent.py`)

Reads only the ranked evidence, identifies what is established, what is
missing and any contradictions. May set `needs_more_retrieval` to trigger
**one** bounded retrieval retry — honored only when evidence is genuinely
thin (≤ `reasoning_retry_max_evidence` chunks) or coverage is below
`coverage_retry_threshold`, so a well-covered question never pays a double
retrieval pass. With no usable evidence it states that
explicitly instead of guessing (grounded answer policy).

`reasoning_agent` also produces `state["legal_reasoning"]` (a serialized
`LegalReasoningChain`, `backend/legal_intel/reasoning.py`): on non-mock
providers it replaces the legacy prose call with one structured IRAC /
subsomption JSON call whose `rule_indices` are validated against
`ranked_evidence` (and fills `reasoning_notes` with its digest for
`reflection_agent`); on mock it runs the legacy flow unchanged plus the
deterministic heuristic chain. `response_generator` also attaches a heuristic
chain in `_parse_final` when reasoning was skipped (fast lane), so every
retrieval answer exposes `answer.metadata["legal_reasoning"]`.

## reflection (`backend/agents/reflection_agent.py`)

Self-critique before answering: did the analysis answer every part of the
question, is every claim citable, could anything be hallucinated, are there
contradictions? Produces a `ReflectionResult`. May request one retrieval
re-run (`should_retry_retrieval`), bounded by `MAX_REFLECTION_ITERATIONS=1`,
the shared retrieval retry budget, and the same sufficiency gate as the
reasoning agent (no retry when evidence is rich and coverage is high).
Falls back to a heuristic reflection without an LLM.

## claim_verification (`backend/agents/claim_verification.py`)

Post-synthesis, pre-citation-stripping pass (spec §20/§21/§44): runs between
`response_generator` and `citation_verification`. Splits the draft into
substantive statements (headings, source lists and short connectors skipped),
grades each against the evidence with deterministic heuristics
(`direct`/`indirect`/`insufficient`/`contradictory`, reusing the coverage
auditor's discriminative terms plus a conservative number-mismatch check) and
attaches the resulting `Claim` list to the `FinalAnswer`. Insufficiency
declarations (« …n'est pas couverte par les extraits [1] ») are excluded from
claims: they are status statements, not legal statements, and must not earn
citation/support credit. Insufficient claims no longer raise user-facing
warnings (they stay in `trace`/`metadata` for observability — the UI shows a
generic AI disclaimer instead); contradictory ones also set
`requires_human_review`. Recomputes
`confidence_breakdown.legal_support_confidence` as the supported-claim
fraction dampened by the contradicted share and (at half weight) the
unsupported share, then recalculates the aggregate with claim support and the
pre-draft EVIDENCE coverage — answer-text coverage is kept as diagnostic
metadata only, because an abstention that restates the question's terms must
not inflate confidence. Contradicted, LLM-unverified or abstaining answers
are capped below the serving thresholds.

With a real LLM provider (`claim_llm_refinement_enabled`, skipped for the
`mock` provider), heuristic-supported claims are then re-graded by an LLM
entailment check (`CLAIM_VERIFIER_SYSTEM`, verdicts
`explicit`/`inferred`/`unsupported`/`contradicted`) that catches what term
overlap cannot: provisions applied to a legal mechanism they do not govern
(e.g. the matrimonial-regime "passer seul un acte" article cited for a
divorce conclusion) and inexact numbers/durations. The refinement only ever
downgrades support and fails open to the heuristic grades. Claims the
refinement downgrades are recorded in `FinalAnswer.metadata`
(`inferred_claims` / `unverified_claims`); purely heuristic flags stay dev-side
warnings (they are too noisy on paraphrased answers to show to users).

## citation_verification (`backend/agents/citation_verification.py`)

Post-synthesis judge: runs AFTER `response_generator`. Parses `[n]` citations
from the raw draft and resolves each against the actual evidence list. Verified
citations are kept; fabricated or unresolvable ones are counted before cleanup,
then removed from the answer and recorded as warnings — never silently kept.
Its verdict is synced into the `FinalAnswer` without scaling confidence twice.

## response_generator (`backend/agents/response_generator.py`)

Composes retrieval answers strictly from numbered evidence excerpts, citing
every substantive statement. Direct conversation and stable general-knowledge
routes skip retrieval and citations; general answers use model knowledge only
for concepts that do not depend on a current or jurisdiction-specific text and
receive an explicit ungrounded-note.

The prompt leads with the question, then the evidence block; conversation
history comes LAST in a "do not repeat" frame (leading with history made the
7B model repeat previous answers for the new question). One corrective retry
asks for `[n]` citations when the draft has none; a second, independent
corrective retry fires when the draft DECLARES the question uncovered although
the deterministic coverage audit says the evidence covers it
(`RESPONSE_ABSTENTION_CORRECTIVE`); a third fires when the draft CONTRADICTS
the cited excerpts on numbers/durations (`RESPONSE_CONTRADICTION_CORRECTIVE`,
naming the conflicting claim — the downstream claim_verification re-checks the
final draft). If the abstention persists, the
answerability gate (`backend/agents/answerability.py`) caps the confidence:
flat refusal → ≤ `human_review_threshold` (0.40, the low-confidence
replacement takes over); partial answer with some grounded content →
< `confidence_threshold` (0.54) so a declared gap can never display a high
badge. Caveats confined to the mandated « ## Points d'incertitude » section
are ignored — that section exists to declare gaps, so following the format is
not punished. The detection is phrase-based, accent-insensitive
(`abstention_detected` / `abstention_partial` in `FinalAnswer.metadata`), and
abstaining answers are excluded from the answer cache.


User-message composition adds (after the unchanged `Preuves:` excerpt block,
with no lines starting with `[n]` so mock excerpt parsing is untouched) the
deterministic calculation lines, optional case-memory block (explicitly marked
non-citable as `[n]`), the formatted `legal_reasoning` plan (explicitly marked
as guidance, not a source), and a persona style directive from
`user_preferences.persona` (`citoyen` → plain language + « Concrètement, que
faire maintenant ? », `juriste`/`etudiant` → moyens, conditions, subsomption and
contre-arguments) — all keeping `[n]` citation rules on legal statements.
Linked-case turns (`case_id`/`case_memory_text`) never take the fast lane.

## output_guardrail (`backend/agents/output_guardrail.py`)

**Not wired into the chat graph anymore** (removed as the terminal node: it
replaced answers with the low-confidence fallback too often). The module —
and its tests — remain available. What follows describes its behavior when
used; none of it currently runs in the chat pipeline (in particular the
confidence fallback, the disclaimer appending, and the claim-caution note no
longer modify chat answers).

Final policy gate. Performs unsafe-output checks, then replaces any non-refused
retrieval answer below confidence 0.55 with a localized insufficient-information
message (citations/evidence are cleared and `low_confidence_fallback` is set).
Two exemptions keep verified content instead of the wholesale fallback:
partial answers flagged `abstention_partial` (they still answer part of the
question), and **contradiction salvage** (`salvage_contradicted_claims_enabled`):
when only SOME claims contradict the sources (and the corrective redraft already
failed upstream), the contradicted sentences are stripped, a caution note is
appended, confidence is pinned between `human_review_threshold` and 0.54, and
the verified remainder is served with `salvaged_contradiction` metadata — an
answer that was ALL contradiction still gets the fallback.
Safety refusals take precedence; direct/general routes are not subject to that
retrieval-confidence fallback. Sufficiently grounded answers receive the
appropriate legal disclaimer (French/English). When claim verification flagged
deductions or unverifiable statements
(`FinalAnswer.metadata["inferred_claims"]` / `["unverified_claims"]`), a
bilingual caution note is appended to the answer body before the disclaimer —
this note is user-facing and survives the production wiping of internal
warnings.

## refusal (`backend/agents/refusal.py`)

Terminal node for blocked queries. Returns a `FinalAnswer` with
`refused=true`, the guardrail flags and a bilingual explanation.

## Interaction with shared services

```mermaid
sequenceDiagram
    participant G as LangGraph nodes
    participant C as AppContext
    participant L as LLM (LiteLLM / mock)
    participant R as Retriever
    participant M as MemoryStore
    participant K as Cache

    G->>C: read ctx.llm / retriever / memory / cache
    G->>L: complete_json (plan, reflect, generate)
    L-->>G: pydantic-validated result (1 corrective retry)
    G->>R: retrieve(tasks) — parallel workers
    R-->>G: EvidenceChunk[]
    G->>M: load_buffer / recall / append_turn
    M-->>G: messages, memories, preferences
    G->>K: get/set cached embeddings & results
    Note over G: any failure → deterministic fallback<br/>+ entry in state.errors / state.trace
```
