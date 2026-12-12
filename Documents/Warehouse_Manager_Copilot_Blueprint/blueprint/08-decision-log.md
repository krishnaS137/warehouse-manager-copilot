# Blueprint decision log and change control

**Status:** draft for final approval; records decisions as expressed in chat, not tested behaviour.

## Accepted
1. Python modular monolith; LangGraph; coordinator plus insights and execution specialist; deterministic protected policy/tools; no extra AI agents.
2. Gemini free primary, automatic Groq free fallback for eligible errors. Record provider in internal logs, no manager-facing backup notice. Free-tier availability/account setup unverified.
3. Model interprets, code validates; no arbitrary SQL, no model approvals, no business write until explicit manager approval of bound preview and service revalidation.
4. Suggestions remain nonblocking response text. Only a manager-requested action leads to a preview, including a mixed message that explicitly requests action. One pending preview per conversation; UI/server lock new chat while pending; read-only views available; durable preview.
5. Existing preview may be approved/rejected during model outage if UI, database and deterministic protected executor work; no new free-form reasoning promised.
6. Revalidate relevant changes; editing supersedes preview; approval replay returns saved result; read-back uncertainty triggers bounded read retry/result lookup, not blind write retry.
7. Extend D14 with retrievable displayed ordered result references and recent business refs beyond 10-turn model window. Prefer latest relevant list unless explicitly historical; recheck current data and don't remap to a new list.
8. Multiple eligible matches for partial staff name: choose deterministically, show full name; explicit full name never silently substituted. Suggest next eligible shift where possible, not exact availability inferred from due dates.
9. Approved task target/conflict rules must distinguish idempotent retry from separate legitimate business requests; per-action policy.
10. Open orders are demand not automatic physical reservations; priority then cutoff planning. Partial pick allowed, no partial shipment; record actual picks by order line/batch/bin as protected commitments; no silent reallocation; handover deducts exact picked quantities atomically.
11. Unknown perishable expiry and QC FAIL block unsafe use; valid through expiry local date. Expiry correction / QC release not available as general business action in initial scope; disclose limitation.
12. Multi-batch stock adjustment requires explicitly supplied/confirmed breakdown and preview; no model-invented batch quantities.
13. WH-02 can be updated only as effect of approved transfer to/from WH-01; no general WH-02 management; perishable WH-02 inbound blocked. User does not need assessor clarification.
14. Rotation: eligible perishables earliest expiry; nonperishables oldest receipt, stable tie-break. Preview exact selected batches; missing facts must not be invented.
15. Chronological seed history / ledger; request-scoped time in preference to mutable global clock; update-path constraints and commitment accounting must be tested.
16. Code generated with AI must be reviewed/tested; AI usage evidence retained. User approved blueprint and requests hand-written, guided, step-by-step implementation in chat. User reports no existing project or repository; ask to inspect any code before modifying it.

## Approved design defaults requiring implementation validation
- Proposed per-order risk allocation algorithm, null-cutoff ordering, source bin/rotation and picked-claim calculations: `05-domain-and-data-spec.md` §§1–3.
- Proposed quality-state representation, exact per-batch adjustment handling, preview/commitment lifecycle and target policies: `05-domain-and-data-spec.md` §§4–8.
- Proposed model timeout/step/retry budgets: `06-agent-api-contracts.md` §5. Account quotas override these; no guarantee all model providers work.
- React/FastAPI selection accepted by user; Streamlit is an acceptable alternative but is not selected for the initial baseline. No untrusted public deployment without identity/security.
- API contracts are logical typed outlines and per-action field mappings; concrete OpenAPI and JSON Schemas are not yet written/tested. Freeze each before implementation of that action.

## Conflicts and superseded material
- Later nonblocking suggestions supersede Phase 2/4 D16/REC text about multiple automatically ready previews.
- Later result-memory decision extends D14 beyond a sole latest-list marker.
- Phase 4 overrides Phase 2 staff count and other explicitly listed items.
- Partial picking without partial shipment and picked claims supersede Phase 2 suggestions that any closed partial pick sets order PICKED, and Phase 4's dispatch rule that could choose new batches at handover.
- Per-request clock supersedes mutable `sys_clock` as production query truth; expiry boundary `< local_today` supersedes inconsistent ACT-19 wording.
- This remains mock/simulation, not physical warehouse observation or production-ready system.
