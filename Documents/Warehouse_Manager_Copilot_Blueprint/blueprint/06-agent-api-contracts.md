# Agent, tool and API contracts — detailed review draft

**Status:** proposal for blueprint approval; no implementation/test results. Complements 02-tool-contracts.md (all 31 capability mappings) and 05-domain-and-data-spec.md (domain rules). Field names are illustrative and must be frozen before affected implementation. Untrusted external/user/tool text never changes authority.

## 1. Agent-to-agent handoff
Shared identifiers: conversation_id, run_id/correlation_id, action or insight type, as_of; validated reference IDs. A model returns typed intent `{kind: insight|action|mixed|clarify|out_of_scope, requested_capabilities, entities, requested_time, reference_hints}`. This is a proposal only. Application code checks schema, supported capability, resolution candidates and scope; an invalid/ambiguous interpretation is a clarification or error, not a write. Model cannot provide authenticated approval.

**Coordinator → insights:** capability ID(s), validated filters, business date/as_of, context references. **Insights → coordinator:** structured findings, display order, deterministic data/figures, missing/unassessed fields, provenance, as_of, suggested action candidates with nonbinding reasons. **Coordinator → execution:** requested action only after user explicitly requests it, resolved identifiers or candidate hints, source result reference. **Execution → coordinator:** missing inputs, conflict or refusal, or exact validated preview record. No extra agent receives permission to approve/write.

## 2. Conceptual typed results
Read result: `status=ok|empty|missing_data|error`, `capability`, `as_of`, `period`, `items[]`, `metrics`, `missing[]`, `rule_description`, `source_refs[]`, `suggestions[]`. A displayed list record stores conversation, result_id, type, timestamp, ordered `{position, entity_type, entity_id, related_ids, snapshot_fields}`, exactly matching presented order. Only business-safe relevant facts sent to model; snapshot is historical, not authoritative current state. `status=missing_data` may have partial findings if explicitly labeled.

Action preparation: `action_code`, `conversation_id`, `payload` (action-specific typed schema from 02), optional `reference_context`; response `ready|needs_input|conflict|invalid|error` with reason, missing/alternative fields, existing business ref as appropriate. `ready` returns persisted preview id and exact display payload, warnings, expected effects and version. Preview cannot authorize business mutation. Tools must not expose generic SQL, unrestricted IO, or arbitrary network actions.

Approval execution: `preview_id`, manager decision event `approve|reject|edit`, expected content version/hash, optional structured edit. Server checks conversation ownership/single local-manager assumption, current status, exact content and policy. For approve, protected executor validates and commits business effect + status + result ref + transactional audit/outbox. Response `committed|rejected|superseded|stale|invalid|outcome_unknown|error` with truthful result and correlation; postcommit read errors trigger bounded read retries and lookup, no blind re-execution.

## 3. Permissions and tool registry
| Capability | Coordinator | Insights agent | Execution agent | Approval service |
|---|---|---|---|---|
| Read filtered warehouse data / deterministic insights | via specialist | yes | scoped reads for preparation | revalidation as required |
| Resolve references and eligible candidates | orchestrates | read-only support | yes, with validated hints | read-only verification |
| Prepare action / persist preview | delegate | cannot write business | yes through preparation service | may create updated preview on edit |
| Approve/reject | no | no | no | only after manager UI event |
| Business transaction | no | no | no direct write; workflow hands off | protected executor only |
| Model call | bounded | bounded | bounded | unnecessary for existing preview approval |

A client without authentication is safe only in a restricted local trusted environment; API handlers enforce preview lock and policy even if UI is bypassed. One pending preview per conversation. No real outbound messaging; only outbox writes.

## 4. API/event outline
Candidate application interfaces (all JSON; exact request/response schemas to be finalized when freezing contracts):
- Create and fetch conversation; append user message with conversation id and client request id; return structured response or preview pointer.
- Fetch conversation transcript, displayed result references and pending preview; read business record/outbox/audit within allowed scope.
- Approve/reject/edit preview using `preview_id`, expected preview version/hash and explicit UI decision; repeated approved request returns stored result. Edit supersedes current preview and creates revised one only when valid. Incomplete edit can yield clarification without an unsafe write.
- Non-AI read views available during model outage if UI implements them. Do not claim that arbitrary free-text chat works without the model.
- HTTP results distinguish invalid input, missing/ambiguous fields, preview conflict/stale, unavailable model, noncommitted failure and committed/outcome-unknown. Avoid returning secrets/raw provider exceptions.
- UI consumes structured states `running|waiting_input|waiting_approval|success|refused|failed|unknown`; suggestions are text/nonblocking. Preview remains visible across refresh; when pending, server rejects new conversation messages except explicitly supported clarification/edit control, even if client UI is bypassed. Other read-only screens remain accessible.
- Model gateway interface receives role, structured messages/context, capability schemas, request budget. Returns validated provider-neutral model response or typed failure. Gemini↔Groq adaptation must not assume provider-specific tool-call transcript is portable; reconstruct from application-owned state. Bounded retries for transient/429 and limited schema-repair attempts; no indefinite loops, no paid fallback, no model call for executing an already-approved preview. Log provider internally but no normal manager notice.

## 5. Operational budget and logs
**PROPOSED DEFAULT:** configurable limits per request: max 8 model/tool reasoning steps, 2 total provider attempts per provider (including initial call), 30-second model-call timeout and 90-second end-to-end active-run budget, with any `Retry-After` honored only up to remaining budget. Human preview waiting is not counted as an active run timeout and persists without expiry per D4. Exact provider quota enforcement depends on account settings; zero API spend requires free project/models and no billing/paid fallback, not simply these timeouts. Escalate or explain when budget exhausted, never execute an unapproved action.

Logs: correlation/run/preview IDs, operation, actor, provider/model, timestamps, outcome, duration and validation/refusal reason; redact API keys and minimize text/warehouse data. Atomic committed event + business write; record failed transaction separately, and surface audit-write failure honestly. An append-only audit DB is not tamper-proof against a privileged machine owner.

## 6. Retry matrix
| Fault | Behaviour |
|---|---|
| model 429 / transient | bounded Gemini retry then eligible Groq fallback, no UI provider notice |
| both unavailable | clear AI-unavailable message; allow saved read views / deterministic approval if infrastructure healthy |
| validation / duplicate business conflict | no write; show exact reason and existing ref where safe |
| preview stale | refuse approved operation; offer fresh preview if deterministically feasible |
| transaction fails before commit | rollback; record failure separately if possible |
| commit succeeded but response/read-back lost | read result by same preview; bounded reads; outcome unknown if unable to verify; never perform second write blindly |
| LangGraph resume after commit | executor checks committed preview result; repeat returns existing result |

## 7. All capabilities and per-operation fields
Detailed mapping of 10 insight operations, 20 actions and EXT-01, their initial inputs, effects and conflict keys appears in `02-tool-contracts.md`; hard rules for counts, commitments, rotation and schedule appear in `05-domain-and-data-spec.md`. For each operation the implementation plan must freeze exact required/optional fields, ID resolution, typed errors, side effects, timeout, idempotency, and examples before coding that operation. This is a catalogue + interface outline, not a claim that individual JSON Schema/OpenAPI definitions are complete. Match every operation to an actual executed test in the final matrix.
