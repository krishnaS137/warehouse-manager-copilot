# Architecture diagrams and trust boundaries — review draft

**Status:** Proposed diagrams for final review. Component labels and arrow meanings align with 01-architecture.md; not evidence of implementation. ER is conceptual, not executable SQL.

## A. Context
```mermaid
flowchart LR
 M[Warehouse manager · single local user] -->|chat and explicit UI decisions| APP[Warehouse copilot · modular application]
 APP -->|synthetic context only| G[Gemini · primary]
 APP -->|synthetic context only, fallback| Q[Groq · backup]
 APP -->|local simulated operations| D[(SQLite · mock business data and state)]
```

## B. Components and trust boundaries
```mermaid
flowchart TB
 subgraph U[Manager/UI · local trusted environment]
 UI[React chat and review UI]
 end
 subgraph B[Python/FastAPI modular monolith · policy boundary]
 API[API and session policy]
 CO[Coordinator · LangGraph]
 IN[Insights specialist · reads]
 EX[Execution specialist · prepare]
 READ[Read/query services]
 PR[Preview preparation/validation]
 AP[Approval and execution service]
 MOCK[Mock ERP/WMS/TMS/HR/task modules]
 GW[Model gateway]
 end
 subgraph DATA[SQLite · durable state boundary]
 DB[(Business data, audit, preview, context, checkpoints)]
 end
 subgraph EXTERNAL[External model providers · untrusted results]
 MOD[Gemini / Groq]
 end
 UI -->|chat / approve / reject / edit| API
 API -->|request| CO
 CO -->|route insight| IN
 CO -->|route action| EX
 IN -->|read-only call| READ
 EX -->|prepare only| PR
 API -->|explicit approval event| AP
 AP -->|validate and transact| MOCK
 PR -->|read and validate| MOCK
 READ -->|read| MOCK
 MOCK -->|query / approved transaction| DB
 AP -->|preview decision / result| DB
 CO -->|checkpoint and references| DB
 CO -->|bounded inference| GW
 IN -->|bounded inference| GW
 EX -->|bounded inference| GW
 GW -->|fictional prompt / model output| MOD
```
Tool output, DB notes and model response are untrusted as instructions. Approval must be verified by the server; UI alone is not a security boundary. No authentication means no untrusted exposure. Graph checkpoint and business transaction are separate durability units.

## C. Coordinator graph
```mermaid
flowchart TD
 A[Manager request] --> B{Pending preview?}
 B -->|yes| L[Require UI decision; permit read-only views]
 B -->|no| C[Coordinator interprets + validates]
 C -->|insight| D[Insights reads/calculates]
 D --> E[Answer + optional nonblocking suggestion]
 C -->|explicit action| F[Execution prepares action]
 D -->|mixed message explicitly requested action| F
 F --> G{Preparation result}
 G -->|missing / conflict / invalid| H[Clarification or refusal]
 G -->|ready| I[Stored preview]
 I --> J{Manager decision}
 J -->|reject| K[Reject and audit]
 J -->|edit| F
 J -->|approve| V[Protected service revalidates]
 V -->|stale| S[Refuse / refresh]
 V -->|valid| W[Commit business result + preview + audit]
 W --> X[Read-back or recover by preview ID]
```

## D. Sequence: insight → action → approval
```mermaid
sequenceDiagram
 actor M as Manager
 participant UI as Web UI
 participant C as Coordinator
 participant I as Insights
 participant E as Execution agent
 participant P as Preview service
 participant A as Approval/executor
 participant DB as SQLite
 M->>UI: Which pick bins are low?
 UI->>C: Chat message
 C->>I: Read insight request
 I->>DB: Retrieve and calculate through read tools
 DB-->>I: Structured findings
 I-->>UI: Ordered list + optional nonblocking suggestion
 UI->>DB: Persist displayed list references through API
 M->>UI: Assign first low bin to Ravi
 UI->>C: Follow-up
 C->>DB: Resolve latest relevant displayed list
 C->>E: Validated target and requested action
 E->>P: Prepare with missing details / candidate
 P->>DB: Check current facts and store preview
 P-->>UI: Exact preview
 M->>UI: Approve
 UI->>A: Explicit decision + preview version
 A->>DB: Revalidate and atomically commit task + result
 A->>DB: Read back same result
 A-->>UI: Task status and reference
```
Ordering of presentation and persistence must be designed to avoid mapping a list that was never shown; use stable result IDs and handle delivery failures.

## E. Sequence: post-commit fault
```mermaid
sequenceDiagram
 actor M as Manager
 participant UI as UI
 participant A as Protected executor
 participant DB as SQLite
 participant G as LangGraph checkpoint
 M->>UI: Approve preview
 UI->>A: Approve(preview ID)
 A->>DB: Revalidate, commit task and preview result
 DB-->>A: Commit succeeded
 Note over A,G: Crash or response loss can occur before checkpoint/read-back
 UI->>A: Retry / recover same preview
 A->>DB: Look up committed result for preview ID
 DB-->>A: Original task reference
 A-->>UI: Return original result; no second task
```
If lookup is unavailable, show unknown outcome and retry read; do not assume failure or reissue the business mutation.

## F. Conceptual entity relationships
```mermaid
erDiagram
 CONVERSATION ||--o{ TURN : contains
 CONVERSATION ||--o{ RESULT_LIST : displays
 RESULT_LIST ||--o{ RESULT_ITEM : orders
 CONVERSATION ||--o{ PREVIEW : owns
 PREVIEW ||--o| BUSINESS_RESULT : produces
 WAREHOUSE ||--o{ ZONE : contains
 ZONE ||--o{ BIN : contains
 SKU ||--o{ BATCH : identifies
 BATCH ||--o{ STOCK_BALANCE : held_as
 BIN ||--o{ STOCK_BALANCE : contains
 ORDER ||--o{ ORDER_LINE : contains
 ORDER_LINE ||--o{ PICK_COMMITMENT : claims
 BATCH ||--o{ PICK_COMMITMENT : sourced_from
 BIN ||--o{ PICK_COMMITMENT : source
 TASK ||--o{ TASK_LINE : requests
 PREVIEW ||--o{ AUDIT_EVENT : records
 BATCH ||--o{ MOVEMENT : traces
```
Business-result references are polymorphic in the conceptual diagram; actual SQLite design needs explicit validation and supported types. Pick commitments represent an approved schema change and are not currently present exactly as drawn.

## G. Preview state
```mermaid
stateDiagram-v2
 [*] --> PENDING: validated preview persisted
 PENDING --> REJECTED: manager rejects
 PENDING --> SUPERSEDED: manager edits
 SUPERSEDED --> PENDING: new validated preview
 PENDING --> REFUSED: relevant facts change
 REFUSED --> PENDING: fresh preview when feasible
 PENDING --> APPROVED: approval + successful atomic commit
```
The exact naming of outcome_unknown is a response/recovery state, not proof the persisted preview is unapproved or approved.

## H. Deployment
```mermaid
flowchart LR
 Browser[Manager browser · local/trusted] -->|local HTTP| App[Python API + LangGraph · one process]
 Browser -->|static UI assets| App
 App -->|local file read/write| DB[(SQLite database)]
 App -->|HTTPS, fictional data| Providers[Gemini / Groq free APIs]
```
React/FastAPI are the accepted baseline; one process can serve static files or UI may run as a separate local development process. No claim of authentication, public deployment, high availability or multi-user scalability.
