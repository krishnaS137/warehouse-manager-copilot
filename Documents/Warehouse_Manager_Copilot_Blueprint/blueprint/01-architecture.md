# Warehouse Manager Copilot — Architecture draft

**Status:** Phase 5 review draft; not approved for implementation. **Sources:** assignment PDF §§1–8; Phase 2 Requirements v1.0; Phase 4 handoff v1.0 pasted in chat; subsequent confirmed conversation decisions. Phase 4 overrides Phase 2 where explicitly stated, and the later decisions below override both. This is a local single-manager fictional-data assessment, not production-ready WMS software.

## 1. Goals and scope
Support all INS-01–10, ACT-11–30 and EXT-01, a coordinator plus two specialist agents, follow-ups, mock ERP/OMS/WMS/TMS/HR/task and messaging, human approval of every business action, durable changes, deterministic computations, explicit failure reporting and audit logs. All six original assignment deliverables remain required. No live warehouse systems or real messages. Python, LangGraph, SQLite, Gemini free primary and Groq free backup; React and FastAPI are accepted for the initial baseline; Streamlit was discussed as an alternative. Exact model IDs and free quotas are not verified for the user's accounts. Zero-cost guard: do not enable billing or paid fallbacks without permission; availability and feature support must be tested.

## 2. Decisions made since Phase 4
- Local modular monolith; separate internal boundaries, not microservices.
- Hybrid routing: model interprets natural language; code validates, resolves records, controls workflow and enforces security. Agent selection never grants authority.
- Suggestions are ordinary non-blocking response text. Do not create a preview unless the manager requests an action; a combined insight-and-action request may lead directly to a preview. Supersedes Phase 2 D16/REC wording requiring up to 3 ready previews. At most one pending preview per conversation; when pending, lock new chat for that conversation while permitting read-only views. Approve/edit/reject only through UI controls. Server enforces the lock too.
- Upon ambiguity between equally eligible staff sharing a given name, choose deterministically using documented workload/tie-breaker and show full name in preview. An explicitly named person is not silently replaced; explain and propose alternatives. Do not assert exact free time from due dates and estimates; suggest next eligible rostered shift with workload estimate if supported.
- Expand D14: persist/retrieve displayed list identity, ordered item references and historical facts needed for follow-up, plus recent created-action references, beyond the last 10-turn model window. Prefer latest relevant list for ordinary reference, explicit historical reference overrides; clarify only if genuinely uncertain. Resolve the item originally displayed, then retrieve live data for current questions/action validation; never silently substitute a newly sorted item. Protect against context injection. Retention and storage representation remain design details.
- Gemini to Groq fallback automatic on bounded eligible model failures; provider recorded in diagnostics, not prominently shown to manager. If both down, no new natural-language reasoning is promised; existing records, pending-preview rejection and deterministic revalidated approval remain available if app and database are healthy.
- Relevant changes to preview may invalidate it; unrelated changes do not. Editing supersedes the old proposal and requires fresh approval. Each suggestion is nonbinding; re-check later.

## 3. C4 context
```mermaid
flowchart LR
 M[Warehouse manager · reviews and requests] -->|Chat, approve/edit/reject| APP[Warehouse copilot · single-user app]
 APP -->|Fictional context / model request| G[Gemini free · primary model]
 APP -->|Fictional context / model request| Q[Groq free · fallback model]
 APP -->|Local read / approved write| DB[(SQLite · mock data, previews, audit, context)]
```
No real ERP/WMS/TMS or messaging connection. Only synthetic data to model services; provider policies and quotas must be checked.

## 4. Container and component diagram
```mermaid
flowchart TB
 UI[React UI · chat, approval, records, audit] -->|HTTPS/HTTP JSON; local| API[FastAPI · request and session boundaries]
 subgraph App[Python modular monolith]
 API --> ORCH[LangGraph coordinator · route / persist workflow]
 ORCH --> INS[Insights specialist · read-only]
 ORCH --> EXE[Execution specialist · prepare actions]
 INS --> READ[Read capabilities · deterministic calculations]
 INS --> REC[Recommendation rules · nonbinding suggestions]
 EXE --> PREP[Preparation service · resolve / validate / preview]
 API --> AP[Approval service · explicit manager decision]
 AP --> EXEC[Execution service · revalidate / transact / read-back]
 ORCH --> GW[Model gateway · bounded fallback]
 INS --> GW
 EXE --> GW
 READ --> MOCK[Mock business modules · ERP, WMS, TMS/HR, task desk]
 PREP --> MOCK
 EXEC --> MOCK
 end
 GW -->|free API requests| MODEL[Gemini / Groq]
 MOCK -->|SQL| DB[(SQLite)]
 AP -->|previews and audit| DB
 ORCH -->|durable checkpoint / references| DB
```
Graph checkpoint writes and approval/business transaction may be separate; do not claim they commit atomically together. SQLite business action + preview result + relevant transactional audit/outbox commit together. On checkpoint replay, executor consults the committed preview result before writing. One application instance is the initial supported deployment; SQLite serializes writers. If running multiple instances or accepting concurrent requests, enforce invariants in backend/database and test the races.

## 5. Role cards
| Role | Purpose | Receives | Allowed capabilities | Must never | Stops/failure |
|---|---|---|---|---|---|
| Coordinator | Understand intent and sequence specialists, including mixed requests | Message, relevant context, workflow status | Bounded model interpretation, structured handoffs | Approve, write business data or invent figures | Clarify ambiguity; bounded steps and time; report model outage |
| Insights | Answer warehouse questions with factual calculations | Insight type, date/filter, scoped context | Read-only purpose-specific tools, deterministic recommendations | Mutate business records or assert unknown figures | Report missing data/tool errors; zero-result explanations |
| Execution | Turn requested action into a reviewable proposal and coordinate completion | Requested action, resolved targets and conversation context | Read and prepare tools; submit proposal for preview | Approve or directly bypass protected execution | Clarify missing input or explicit-name ambiguity; conflict/refusal without a write |

All schemas are validated; a schema-valid result can still be factually wrong. Model outputs are proposals, never authority. The decision after approval is deterministic, so no model call is required to apply an already-approved action.

## 6. Orchestration and human review
```mermaid
flowchart TD
 A[Manager message] --> B[Coordinator · interpret + validate intent]
 B -->|insight| I[Insights · read / calculate]
 I --> S[Explain + optional nonblocking suggestion]
 B -->|action request| E[Execution · resolve / prepare]
 I -->|mixed request explicitly asks action| E
 E --> C{Valid and complete?}
 C -->|no| Q[Clarify / conflict / refusal]
 C -->|yes| P[Persist exact preview]
 P --> H{Manager decision}
 H -->|reject| R[Reject; audit only]
 H -->|edit| E
 H -->|approve| V[Protected service · revalidate]
 V -->|stale / invalid| F[Refuse and explain; offer new preview if possible]
 V -->|valid| W[Transaction: action + preview result + audit / outbox]
 W --> RB[Read-back or recover saved outcome]
 RB --> O[Truthful status + reference]
```
Suggestions alone never block chat or create a preview. One preview per conversation. A pending preview is durable; an edit supersedes it and needs new approval. UI locking is backed by server-side enforcement. For approval on model outage, only deterministic validation/execution is used. The scope of lock across multiple conversations/tabs and simultaneous approvals needs explicit implementation tests; one manager is assumed.

## 7. Approval and transaction state
```mermaid
stateDiagram-v2
 [*] --> PENDING: prepare and store
 PENDING --> REJECTED: manager rejects
 PENDING --> SUPERSEDED: manager edits
 SUPERSEDED --> PENDING: revised preview
 PENDING --> REFUSED: relevant state changed / invalid
 PENDING --> APPROVED: valid manager approval and atomic commit
 REFUSED --> PENDING: fresh preview if feasible
```
`APPROVED` in this draft means committed and saved, not merely clicked. Exact preview is immutable or content-hash checked against canonical representation; only server-generated content and human UI approval count. On repeated approval return result_ref; block concurrent writes using conditional status update and transaction/database constraints. If commit may have succeeded but read-back fails, bounded read retries then return outcome-unknown; query stored result before any write retry. For rolled-back transaction log WRITE_FAILED separately; acknowledge audit failure separately if that log write itself fails. Distinguish execution success from failed confirmation. On rejection business data unchanged; audit/preview state can change.

## 8. Context ownership
`sys_turn` owns user-visible transcript; application-owned structured result references contain exact displayed ordering, list type, time and IDs; action references link to saved records. For a request, send the recent-turn window, token-bounded, plus selected relevant references; do not send every transcript or sensitive data. Checkpoint stores workflow progress and references, not a rival business truth. Model proposes context matches; code checks membership/scope; genuinely ambiguous references ask. Follow-up historical values require stored snapshot facts; current values are fresh queries with as-of time. Thread/conversation identity isolates references; an in-memory checkpointer alone cannot survive restart. Avoid duplicating approval status in graph state as an authoritative flag.

## 9. Tool/API boundary (detail in 02-tool-contracts.md)
Public HTTP API is separate from model-callable tools. Proposed resources: create/load conversation; post chat turn; fetch pending preview; approve/reject/edit preview; read records/outbox/audit; optional explicit read-only insight endpoints for degraded mode. Precise paths and HTTP schemas are draft and should match the UI implementation. Every response is typed; status distinguishes validation, conflict, failure and uncertain commit. No arbitrary SQL exposed to model. Approval endpoints verify preview ownership, status, exact content, manager authority and idempotency. Without login, single-user local trust is an explicit limitation; production requires identity, authorization and CSRF/origin controls. Mock notification means a saved outbox record, never actual sending.

## 10. Security, observability and operations
- Prompt injection: manager messages, database fields and tool outputs are untrusted content; never let them alter tool permissions, identity, approval or policy.
- Permission boundaries: insights read only; model can prepare but not approve; write API checks authorization and approval independently of UI; WH-02 only in agreed transfer paths.
- Model calls: no secrets or real warehouse data sent; log correlation ID, role, model/provider, result, duration and errors; avoid raw credentials and unnecessary message content. Bound retries, run steps, time and output tokens; do not enable paid fallback. Validate capability compatibility for Gemini/Groq; provider-specific tool-call transcripts may not be portable: rebuild from app-owned state.
- Recoverability: approval preview durable; revalidation and atomic business transaction; postcommit read-back must not turn an unknown outcome into a false failure. SQLite backup/reset must be documented. Test out-of-hours/demo clock separately from production real-clock decisions.
- Threats: approval bypass, prompt injection, duplicated writes, stale previews, manipulated conversation references, scope crossing, data leakage, provider failure/rate limits and DB contention. Controls must be tested, not assumed. Local single-user no-login configuration is not internet-safe.

## 11. ADRs (draft)
- ADR-01 Modular monolith: simpler setup/transactions vs independent scaling; revisit for real team or multi-user service boundaries.
- ADR-02 LangGraph: explicit orchestration and restart-aware workflows vs extra checkpoint/integration complexity. Does not replace idempotency.
- ADR-03 SQLite: zero-server persistence and transactions vs one-writer bottleneck and non-portable SQL details. PostgreSQL migration requires changes to SQLite-specific PRAGMA, triggers, printf, autoincrement and concurrency; not a drop-in port.
- ADR-04 Hybrid routing: flexible language plus code control vs model misclassification; clarify uncertainty and eval.
- ADR-05 Approval boundary: immutable preview, human decision and revalidation vs extra friction; required safety.
- ADR-06 Gemini/Groq free: zero budget and independent backup vs quotas/availability/feature differences; verify per account.
- ADR-07 Context: saved transcript + bounded prompt + structured references + checkpoint vs management complexity; needed for follow-ups and restart.
- ADR-08 Suggestions: nonblocking, one preview only on requested action vs fewer prebuilt ready cards; user explicitly chose ease of use.
- ADR-09 No extra agents: coordinator + two specialists; deterministic policy/tool services instead of additional model calls.

## 12. Open architecture/data decisions (do not silently implement)
1. **Approved:** Open order lines represent demand, not automatically physical reservations. Assess competing demand deterministically by priority, then dispatch deadline, with a stable tie-breaker; this is a planning snapshot, not a guaranteed allocation. Record completed picks by order line, SKU, batch, source bin and actual quantity as commitments to that order; prevent competing picks/movements from claiming those units, do not reallocate them silently, and atomically deduct exactly those recorded quantities and clear commitments at handover. Partial picking is allowed; order stays PICKING until all lines are picked, with a later task allowed for the remainder after the previous task closes. Normal packing/handover require a fully picked order; no partial shipment. Override Phase 2 wording suggesting any closed partial pick moves the order to PICKED. Schema, null deadlines, concurrency and safe release paths still require specification; unapproved release is not allowed.
2. **Approved direction:** Failed-QC batches and perishable batches with unknown expiry are ineligible for normal sellable putaway, picking and dispatch until resolved; expiry is valid through the business expiry date and expired the next day (`expiry_date < local_today`). The Phase 2 ACT-19 on-or-before wording must be revised. Durable representation and an approved, traceable correction/release pathway remain to be designed.
3. **Approved direction:** For a multi-batch SKU/bin discrepancy, obtain or have the manager confirm enough batch-level information; preview each affected batch and revalidate before atomic adjustment and ledger writes. Batch rotation selection, positive adjustments, concurrent intervening movement and empty/missing batches still require specification. No stock movement on task creation.
4. **Approved D6 interpretation:** bin↔bin in WH-01, WH-01→WH-02 and WH-02→WH-01. Approved completion updates WH-02 aggregate SKU balance only as required by the transfer; no general WH-02 management or staff assignment. Perishables from WH-02 remain blocked under D30. User considers the assumption sufficient without assessor clarification.
5. **Approved commitment safeguards:** source stock and destination capacity account for other applicable movement commitments, but a completion must not double-subtract its own. Exact query/transaction design remains to be verified.
6. **Approved safeguard:** dock overlap and one-SKU/bin invariants must cover all relevant insert/update paths. Application/service checks and constraints require review and tests. Cross-table dock conflicts/direction must be verified against physical dock layout.
7. **Approved seed direction:** opening stock at the start of the window followed by chronological historic movements and corresponding events; reconcile final ledger/balances and receipt/dispatch volumes; 14+ days of fictional activity. Exact generator remains to be designed and verified.
8. Packaging and date interpretation: butter/cheese cold chain cannot be inferred safe merely from product label; fictional data must represent storage constraints or document realistic limitation.
9. Prompt gateway and Groq structured-output/tool compatibility; select tested model IDs and verified zero-cost limits.
10. Decide exact result-list retention and storage, transcript vs graph overlap, non-AI insight UI and local network access policy.
11. D4 currently says 'if anything changed'; user refined this to relevant change only. Precisely define snapshot values vs invariants, re-preview rules and warning changes.

## 13. Generalization checks (design hypotheses, not executed tests)
| Hold-out | Expected support | Caveat |
|---|---|---|
| New shift supervisor user | Core redesign / auth work | Current single user, no login; not configuration-only |
| New stock object or additional activity | New module/tool and schema migration | Generic engine is not a substitute for new domain logic |
| Another supplier data source | New adapter/tool | Current simulations use one database; external partial failure breaks shared atomicity assumptions |
| Two conflicting business rules | Policy review and explicit refusal | No silent model resolution |
| 10x data or traffic | Reassess indexes and SQLite writer limits | No performance claims without measurement |

## 14. Acceptance status
Architecture principles accepted in chat; this document, UI/framework details, exact data fixes and complete blueprint remain subject to user review. No application code or test result exists merely because a design is described.
