# Warehouse Manager Copilot — consolidated blueprint review

**Status:** User approved blueprint and requested guided, file-by-file implementation. No application code written and no project tests run at time of packaging; verify all design assumptions while implementing. See original assignment PDF, Phase 2 Requirements v1.0 and complete Phase 4 handoff pasted in chat for source detail; later decisions below override conflicting text. The 9 December date belongs to the supplied handoff, not a verified current submission deadline.

## Purpose
Provide one review entry point before explicitly approving Phase 6 and beginning implementation. The assignment remains all 10 insight activities, all 20 action activities, and six submission deliverables; EXT-01 remains an additional mock-only feature. This is not a production-ready warehouse system.

## Documents in this package
1. `01-architecture.md`: goals, context/container/orchestration and approval-state diagrams, role cards, boundaries, ADRs, security, context, failure modes, and unresolved technical issues.
2. `02-tool-contracts.md`: common typed envelopes and first-pass logical contracts for INS-01–10, ACT-11–30 and EXT-01, plus an illustrative FastAPI surface. Entries are implementation planning, not tested functionality.
3. `03-phase6-plan.md`: proposed milestone dependencies, per-activity test matrix, shared security/reliability cases, and risk register. Test definitions are not actual results.
4. `04-focused-data-review.md`: accepted warehouse scope, stock commitments, batch rotation, seed history, recovery and clock directions, with remaining implementation details.
5. `05-domain-and-data-spec.md`: detailed stock, demand, commitments, batch, QC, clock, seed and per-action conflict policies.
6. `06-agent-api-contracts.md`: agent handoffs, typed envelopes, permissions, API outline and failure budgets.
7. `07-diagrams-and-trust.md`: context, component, graph, sequence, ER, state, trust and deployment diagrams.
8. `08-decision-log.md`: accepted and proposed defaults, overrides and change control.
9. `09-implementation-contracts.md`: logical field-level contracts for 10 insights, 20 actions, EXT-01 and public API.
10. `10-phase4-consolidated-summary.md`: faithful summary of Phase 4; original full SQL, master data and seed pins remain in the chat handoff, not a verbatim file.
11. Original assignment and Phase 2 PDFs remain source documents; the traceability spreadsheet and AI-usage log were described but not supplied and cannot yet be updated.

## Agreed architecture and behaviour
- Python modular monolith; LangGraph coordinates a coordinator, read-only insights agent and action-preparing execution agent. Gemini free primary; Groq free fallback for eligible model failures, without a provider notice in normal UI. Verify actual keys, free-tier quotas and supported structured/tool calls. React + FastAPI is accepted for the initial baseline; Streamlit is an alternative.
- Deterministic code and scoped tools calculate all figures, validate rules, enforce permissions and execute approved writes. Models propose interpretations, do not approve or directly write. User-visible suggestions are plain nonblocking text, not automatic previews.
- A manager-requested action receives at most one durable pending preview per conversation. Lock new chat while pending, permit read-only navigation; Approve/Edit/Reject are UI events enforced server-side. Edit needs a new preview; rejection does not change business records. Revalidate relevant current state after approval; unrelated changes do not invalidate. Commit action, preview result, applicable audit/outbox and ledger atomically. LangGraph checkpoint and database transaction can be separate; recover from committed preview result. Retry reads after uncertain postcommit read-back; never blindly retry writes.
- Conversations persist transcript, result-list references with displayed order and timestamps, recent action references and checkpoint state. Model context is a bounded recent window plus relevant retrieved data. Default references to the latest relevant displayed list, preserving the item actually seen. Explicit historical references use the appropriate stored list. Ask only on genuine ambiguity and re-read current data for current questions/actions.
- When multiple eligible staff match a partial name, deterministically choose, show full name in preview and allow edit; an explicitly named person is not silently replaced. Suggest another eligible shift if supported, but do not claim an exact future free time. Overload is a warning under D9.
- Open order quantities are demand, not automatically allocated physical stock. Risk assessment uses priority, cutoff, stable tie; already-picked actual units are recorded by order line/SKU/batch/bin and committed to that order, protected against other claims. Partial picking is allowed; no partial shipment: order stays PICKING until all lines picked, later pick task can cover remainder, then packing and handover may proceed. Handover deducts actual recorded picked units once and clears commitments in one transaction. A general release operation for picked commitments is not yet defined and must not be invented.
- Quality-failed or perishable unknown-expiry stock cannot be used unsafely. Expiry valid through local expiry date; expires the following day. General expiry correction or QC-release through the copilot is not included in the initial scope; record limitation. Count adjustments spanning batches need confirmed batch-level changes, stale revalidation and approved preview.
- Only WH-01-to-WH-01 bin moves and transfers with one end in WH-01 and the other WH-02 are permitted. Approved transfer completion may update WH-02 aggregate balance only for that transfer; no other WH-02 management. Perishables from WH-02 to WH-01 blocked. User does not require assessor clarification.
- Batch rotation proposes earliest expiry for perishables; oldest known receipt for non-perishables; deterministic ties and exact quantities previewed. Chronological synthetic seed starts with an opening balance then records subsequent events and stock movements; reconcile ledger, balances and daily metrics. Prefer request-scoped business clock to mutable global clock.
- Single manager, no login and mock communications are explicit limitations. Do not expose the service to untrusted users. SQLite has concurrency and portability limitations; production auth, tenancy and larger-scale deployment are out of scope.

## Remaining technical specification checks before affected work
These are not assumed complete or verified by approval of the high-level rules:
1. Define exact allocation calculations that reserve/protect already-picked units without double counting open demand, action commitments or a task's own pending movement; concurrency and cancellation/release. Confirm how null cutoffs and equal priority/time are ranked. Data model needs per-order-line/batch/source-bin pick/commitment data and a transactional lifecycle; no implicit release capability.
2. Design durable quality/hold representation, when it is evaluated, and what happens if quality changes after a pick. No unapproved release/correction path.
3. Specify approved batch-adjustment schemas and handling of stale counts/intervening movement and positive adjustments, alongside batch receipt/expiry facts.
4. Revise `sys_clock`-dependent views for request-scoped local date; SQLite-specific schema cannot be described as directly portable to PostgreSQL.
5. Map every action to a correct conflict/target rule, prevent zero-row/UPDATE bypasses for bin SKU and all dock overlap update paths; verify dock direction and FK checks.
6. Finalize whether conversations, result lists and checkpoints use new tables or carefully versioned application-owned structures; preserve exact displayed order and snapshot timestamps.
7. Choose tested exact free model IDs, per-call timeouts and retry budgets; provider APIs may differ. No free service guarantees availability; no paid fallback.
8. Deliver exact operation schemas, diagrams and full requirement-to-journey-to-test evidence in the existing traceability spreadsheet once supplied. Contract catalogue is a first draft; it must be finalized incrementally and cross-checked against source requirements before corresponding feature implementation.
9. Build and run all tests; real model capabilities and all 30 activities are not verified by this blueprint. Track concrete failures and limitations. Some test doubles are necessary for failure safety but do not replace real-provider checks.

## Phase 6 execution and safety gate
Review `03-phase6-plan.md`, its milestones and test matrix. The user may explicitly authorize implementation while the above engineering details are completed in small reviewed slices; however, each unresolved rule must be specified and approved before implementing the affected behaviour. No external paid services, credentials disclosure, or unapproved schema changes. If user requires every contract and all rules fully approved before any coding, finalize the outstanding checklist first.

## Suggested start after explicit approval
1. Confirm available time and whether an existing repository should be inspected. Acquire free-tier keys privately; do not share them.
2. Agree interface and test ownership; create an incremental setup/one read-only walking skeleton and verify real provider feasibility. Use a safe vertical-slice order before expanding to all activities; this is a development plan, not permission to omit scope.
3. Integrate protected approval executor and transaction/idempotency tests before exposing any mutating action. Generate coherent domain data and implement/test every activity.
4. Maintain requirements and AI-usage evidence; produce real test results, README, demo and limitations. If deadline prevents completion, explicitly report gaps rather than claiming finished.
