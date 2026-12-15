# Phase 6 — implementation and test plan draft

**Status:** User approved the blueprint and authorized guided, step-by-step implementation; plan remains subject to updates and actual verification. Timeline is today/tomorrow per user; exact hours and existing repository unknown. Sources: assignment PDF; Phase 2 Requirements v1.0; Phase 4 handoff; approved conversation refinements. All 30 + EXT-01 remain in scope; no tests have been run.

## Guardrails and feasibility
- No application code or project setup until explicit Phase 6 blueprint approval. Documentation, design review, account research and arranging access can proceed now. Ask for existing code before changing it.
- User can create Gemini and Groq accounts/keys independently; never share keys in chat or commit them. Keep billing disabled where possible; verify free-tier and exact model availability in both accounts. No external network test without an approved implementation or user-performed check.
- The scope is ambitious for two days. Mandatory activities and submission evidence take precedence over optional extension/polish, but no mandatory item is silently dropped. Give realistic progress and record known limitations; no fabricated test results.
- AI-generated code is reviewed, tested and logged. Keep human-approved decisions and unresolved risks visible. A placeholder or simulated model is not proof a real agent works.

## Dependencies and parallelisable work
Before approval, in parallel: user sets up free model accounts, shares existing repository and traceability matrix/AI-usage log if available; architecture and test documentation is reviewed; exact domain rules are decided. No project files containing application code are created now.
After approval: parallel work only when contracts are stable and files clearly owned. Possible independent streams: (A) domain/schema/seed; (B) model gateway/LangGraph with stub interfaces; (C) React/FastAPI shell with typed fake fixtures; (D) test catalogue/docs. Agree interface schemas, ownership and branch integration first. Mock systems/data are dependencies for end-to-end live functionality; AI safety policies and approval executor must be integrated before any real write path. Do not claim people/subagents are available. If one person works alone, timebox streams sequentially, not pretend parallel.

## Proposed milestones and stop/check boundaries
| Slice | Inputs | Outcome / acceptance | Stop before |
|---|---|---|---|
| 0. Setup and high-risk checks | approved blueprint, model keys locally, repo | pinned dependencies/environment, provider smoke checks for structured outputs/tool interaction, clock and schema decisions; account quotas verified | model fallback assumed working without test |
| 1. Walking skeleton | contracts, initial seed | local chat → coordinator → one read tool → stored result → UI; correlation trace; bounded model call; restart test | broad 30-feature implementation |
| 2. Approval vertical slice | one insight + replenishment + protected executor | natural request → preview → reject/approve → persist → read-back → repeat approval; restart and stale checks, no model-required approval | allowing any unrestricted agent writes |
| 3. Domain mock foundation | data model sign-off, schema/ledger | coherent ≥14 days, 15–30 SKUs, 5–10 staff, warehouse/dock/bin/transfer data; constraints and ledger/seed checks | assuming seed coverage without report |
| 4. Read-only coverage | read contracts, data | 10 insights have tested figures, missing and empty cases, recommendations in response | claiming unsupported numbers |
| 5. Actions and completion | action contracts, shared approval | all 20 actions + EXT-01 implemented; valid/invalid/duplicate/rejection tests, completion stock changes, atomic outbox | assuming creating work completes it |
| 6. End-to-end and hardening | full app, working free providers | 31 requirement journeys, model routing/fallback, cross-turn context, safeguards and security, test results | unverified success claims |
| 7. Submission | completed build | fresh README setup, sample data, requirements, architecture/contracts, test results, AI-usage evidence, demo, limitations | submitting without reproducible evidence |

Walking skeleton may initially use controlled test models, but milestone 0/6 independently validate real provider. All dates/estimates should follow actual deadline. Allocation and quality decisions block the affected operations, not unrelated docs or account setup.

## Test matrix
For every activity make at least: (a) an ordinary positive case with actual expected persisted data/response; (b) a missing/invalid or zero case; (c) one meaningful activity-specific edge case; actions additionally test preview approval/reject, revalidation and duplicate semantics. Map tests by INS/ACT/EXT ID and UJ ID. Shared controls can be reusable tests but must demonstrate each operation routes through the common protected path. Test IDs are proposed, not evidence of success.

### Insight-specific checks
| ID | Key test |
|---|---|
| INS-01 | due today vs overdue across previous day; arrived/unreceived; ETA missing; timezone |
| INS-02 | plan vs actual receipts/dispatch, units and signed variance, missing or zero plan |
| INS-03 | past cutoff, near cutoff, stock/dock/shift reasons; missing deadline; no self-subtracted reservation (R1) |
| INS-04 | usable/unusable and open demand, min missing, low picking bin; relevant commitments |
| INS-05 | 85% threshold, bin vs unit capacity, held zones distinct |
| INS-06 | ageing, slow movement, near-expiry, expired, missing expiry/receipt date, date boundary |
| INS-07 | latest completed count and superseded count, planned exclusion, zero expected denominator |
| INS-08 | aggregate numerator/denominator, accuracy, zero/missing hours, time filter |
| INS-09 | eligible headcount, primary hours, workload versus capacity without double counting, unmeasured task |
| INS-10 | safety priority, overdue work, evidence and missing sources; no invented actions |

### Actions and essential edge checks
| ID | Essential tests, alongside shared approval cases |
|---|---|
| ACT-11 | delivery active, dock overlap/time/hours, atomic reschedule |
| ACT-12 | skill/roster, duplicate delivery task, close receives line qty into staging |
| ACT-13 | missing/excess/damaged totals vs receipt, duplicate line/type |
| ACT-14 | received batch, skill, inspection PASS/FAIL and safety on FAIL |
| ACT-15 | source staged quantity, destination capacity/one SKU, multi-batch and completion ledger |
| ACT-16 | context follow-up, several eligible Ravis, reserved/committed source, capacity, conflict, completion |
| ACT-17 | SKU/bin/zone and overlap policy, count completion with actual quantities |
| ACT-18 | verified count, stale expected qty, multi-batch adjustment and balance |
| ACT-19 | valid reason and eligible qty, held capacity, completion and no assumed write-off |
| ACT-20 | same/different locations, stock/commitments, warehouse scope, WH-02 perishable rule |
| ACT-21 | order status/assignee and allocations; partial completion records actual quantities and leaves order PICKING; a later task can pick remainder; only full pick changes order to PICKED |
| ACT-22 | no-op same priority, valid stage, history/notification |
| ACT-23 | order genuinely fully picked, different orders can each have packing task |
| ACT-24 | dock overlap, loader skill, failure on second write rolls both back |
| ACT-25 | unique reference/order, carrier, dispatch deducted only once with correct actual quantities |
| ACT-26 | return exists, qty, inspection outcome before sellable restock |
| ACT-27 | coverage vs reassignment, eligibility, overload warning |
| ACT-28 | safety/maintenance target/type, duplicate policy and escalation |
| ACT-29 | valid state transitions, cancel vs completion, individual completion effects, repeated closure, stale source |
| ACT-30 | exact manager-approved message, date/recipient duplicate/resend, mock only |
| EXT-01 | recipient/contact, exact approved text and data-grounded figures, duplicate/resend, mock only |

### Cross-cutting tests
- Natural language: spelling variations, resolved exact full name vs ambiguous partial name; mixed insight/action; role and policy bypass; unsupported requests; provider output schema valid but wrong entity.
- Conversation: latest relevant list after >10 turns; explicit historic list; identical list types; filtered/paginated ordering matches displayed rows; reference stored only after actually displayed; action references and database changes; concurrent conversations isolated.
- Approval: one pending per conversation on server and UI, persisted restart, edit supersedes, reject only audit, no model can approve, post-preview stock or roster change refuses, unrelated data change does not, model outage with direct manager approval.
- Transaction/idempotence: simultaneous approvals, duplicate retries, crash before/after commit, failed read-back bounded retry/recovery, database unavailable, rollback of business/audit/outbox, independent failure audit failure.
- Safety/security: prompt-injection in tool data and notes, no model-generated SQL or direct write, scope WH-02 exception, no secrets in repository/logs, local-only access assumptions and endpoints, stale entity ID, malformed tool output.
- Data: foreign keys enabled for every connection, per-SKU/bin balance+ledger, opening snapshots vs history, occupancy and zero-stock-row UPDATE triggers, expiry and QC holds, WH-02 reconciliation in both directions, no self-subtract commitment when completing.
- Availability: bounded Gemini retry and Groq fallback; malformed output, 429, timeout, total outage; manager sees no internal provider notice, diagnose provider via logs. Do not automatically call paid APIs.
- Real integration: after keys exist, smoke test actual model tool/structured-output support, multilingual/natural variants, quota handling and restart. Check provider terms and real usage; do not claim passing until run.

## High-risk decisions register
| ID | Issue | Why it matters | Proposed direction / approval status |
|---|---|---|---|
| R1 | D28 all open line qty called reservation; partial picks/order risk | self-shortage, competing orders and incorrect dispatch qty | Approved: demand assessed in priority/deadline order; actual picked quantities committed by order line/batch/bin and protected against competing use; handover deducts recorded quantities and clears commitments atomically. Partial picks allowed, no partial shipment. Schema, concurrency, null deadlines and separately authorized release remain to be specified and tested. |
| R2 | QC FAIL / missing expiry / expiry-date boundary | unsafe stock labelled available | Direction approved: failed QC or perishable unknown expiry blocks normal sellable putaway/picking/dispatch; valid through expiry date. Represent status durably and design authorised traceable resolution; implementation details open. |
| R3 | Count at SKU/bin but batch-level adjustment | several batches cannot be reconciled without a rule | Direction approved: obtain/confirm batch-level changes, preview each and revalidate atomically; allocation, gain and stale-count details remain open. |
| R4 | WH-02 transfer changes satellite balance despite scope limitation | scope and warehouse trust ambiguity | Accepted: only approved transfers to/from WH-01 may change WH-02 aggregate stock; no general remote management; no assessor clarification requested. |
| R5 | One-SKU/bin and dock clash insert-only triggers; empty rows | updates may bypass constraints | Safeguards accepted: review all update and transactional paths; add tests/constraints as required. |
| R6 | Opening snapshot and historical events | reports can contradict ledger timeline | Chronological opening plus corresponding generated stock movements and event records accepted; design and verification remain. |
| R7 | Shift/workload hours and future availability | double counting or false exact availability | one consistent baseline and workload accounting; next eligible shift only; unresolved |
| R8 | No login while API accessible | anyone who reaches API may approve | restrict to trusted local environment, report limitation; auth before exposure |
| R9 | Gemini/Groq free quotas/model interface differ | nonfunctional model fallback or unexpected cost | verify accounts and model support, free-only config, bounded retries |
| R10 | LangGraph checkpoint and business DB crash windows | duplicate writes after replay | business preview result authoritative, idempotent execution and concurrency tests |
| R11 | Perishable missing expiry and storage categories | false safety and unrealistic storage | mark unknown and block unsafe use, clarify cold-storage assumption |
| R12 | D16/REC and D14 revised later in chat | stale documents contradict user wishes | version decision changes and update final documents |

## Submission and evidence
Requirements/assumptions/plan; architecture/roles/diagrams/workflows/contracts; runnable code/sample data/setup README; results for every activity and required failure scenarios; AI prompt/output/review/fix log; short insights-to-action demo and limitations. Existing spreadsheet/log were mentioned but not attached to this conversation; request them before updating or claiming parity. Record actual commands, timestamps and outcomes, not proposed tests as results.

## Approval gate
User reviews architectural choices and resolves R1–R7 needed for correctness. Then explicitly approves Phase 6 blueprint and authorizes coding. This document alone is not approval and does not prove readiness.
