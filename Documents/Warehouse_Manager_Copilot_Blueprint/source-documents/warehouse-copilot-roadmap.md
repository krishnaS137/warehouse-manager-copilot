# Warehouse Manager Copilot — initial understanding and project roadmap

**Status:** Draft for discussion. No architecture, stack or implementation has been approved. Source: AINSERS Warehouse Manager Copilot Fresher Assignment, pages 1–2. Activity numbers below correspond to the assignment. This roadmap is not a substitute for the original PDF.

## 1. The assignment in plain English
Build a chat-based assistant for one warehouse. A manager can ask questions about its operations and request actions. The app uses fictional local data and mock integrations, not live ERP/WMS/TMS connections. It must implement all 30 activities, maintain conversation context, and persist mock-system changes. The assignment is an individual practical assessment.

- **Copilot:** an assistant that helps the manager; it does not get permission to act simply because the manager asked a question.
- **Coordinator:** understands and routes a request to the right specialist(s), combines results.
- **Insights agent:** retrieves and analyses data without changing it.
- **Execution agent:** gathers action details, previews them, and performs an action only after approval.
- **Mock system:** local callable function or API behaving like a business system. A mock write must persist so it can be retrieved later.
- **SKU:** a stock-keeping unit, an identifier for a product variant.
- **Bin / zone / dock:** a storage position / group or area of storage positions / loading or unloading location.
- **Batch / expiry:** a group of product units received or produced together / the date after which applicable stock expires.
- **On-hand / reserved / available:** physical stock / stock allocated to commitments / usable unallocated stock. Exact formula and edge cases need a documented design decision.
- **ERP/OMS:** business resource and order systems; **WMS:** warehouse operations; **TMS:** transport; **HR:** people and shifts.
- **Deterministic calculation:** ordinary code or database logic computes the same result from the same inputs; the language model should not invent figures.

### Required example flow
The manager asks which picking bins are low. Insights retrieves the data. The manager then says “Assign replenishment to Ravi.” Conversation context helps identify what they mean, but ambiguity must be clarified. Execution proposes SKU, quantity, source, destination and owner. The manager reviews and approves; only then does a mock WMS create a task, and the assistant returns its ID. The record must be retrievable. Rejection must leave business data unchanged.

## 2. Full roadmap and approval gates

### Phase 0 — Agree how we work
Establish deadline, available hours, preferred programming language, budget, computer setup, learning preferences, and any assessment rules. Review this roadmap together. **Output:** project working agreement and constraints.

### Phase 1 — Understand the source document
Walk through each of the eight sections, translate each activity into plain language with examples, and explain terminology. Identify stated requirements, interpretations, assumptions, conflicts and questions separately. **Output:** annotated assignment guide and glossary. **Gate:** you can explain the problem and we agree on unresolved questions.

### Phase 2 — Requirements and scenarios
Turn all 30 activities into traceable requirements. For each, record source, inputs, data needed, outputs, rules, missing-data behaviour and testable acceptance criteria. Group related actions without removing any of the 30. Record nonfunctional requirements and submission requirements. **Outputs:** requirements matrix, scope/assumptions log, user journeys, acceptance criteria. **Gate:** review coverage against the PDF.

### Phase 3 — Targeted learning and practice plan
Compare your skills to the requirements; choose a shortlist of lessons and small exercises. Find tutorials for the eventually selected stack; estimate time only after knowing your schedule. Choose whether the near-match full projects are worth building before the assignment. **Outputs:** prioritized, linked curriculum and practice-project checklist. **Gate:** approve a realistic learning path. Any practice coding requires your separate go-ahead; it does not mean the assignment implementation is approved.

### Phase 4 — Domain and synthetic data design
Agree concepts and definitions: available stock, overdue, low stock, slow moving, pick accuracy, labour hours, under/overstaffing, urgency and timestamps. Design 14+ days of coherent data, 15–30 SKUs, multiple bins and docks, 5–10 staff, one managed warehouse, a second transfer location and realistic exceptions. Trace each metric to source data. **Outputs:** domain glossary, entity relationship diagram, data dictionary, seed-data scenarios and example calculations. **Gate:** verify every activity can be supported by the data.

### Phase 5 — Architecture and AI design
Compare feasible stack options, explaining why. Design a coordinator, distinct read-only and execution responsibilities, conversation state, typed tool contracts, mock integrations, action previews, approvals, safe persistence, errors and logs. Decide whether the coordinator itself uses a model or deterministic routing; verify chosen design satisfies the assignment. **Outputs:** context/component and sequence diagrams, agent responsibilities, interaction and state diagrams, technology decision records, tool/API schemas. **Gate:** review understanding and approve architecture.

### Phase 6 — Safety, tests and implementation plan
Design validation of IDs, quantities, stock and bin capacity; warehouse scope and transfer exception; rejected approval; retries and duplicate prevention; audit logging; data handling and secrets. Plan deterministic tests plus model-routing/conversation evaluations. Map all 30 activities to implementation tasks, sample scenarios and tests. **Outputs:** safety model, test matrix, milestone plan, risk register, definition of done and submission checklist. **Gate:** explicitly approve the complete blueprint before assignment implementation.

### Phase 7 — Build in small verified increments, only after approval
Suggested dependency order from the assignment: mock data/integrations → agents → chat UI, with tests throughout. An initial end-to-end slice can prove insight → follow-up → approval → persistent action before expanding to all 30. Explain and review each increment, retaining evidence of AI assistance and human review. **Outputs:** working code, tests and documentation.

### Phase 8 — Verify and submit
Run and record tests/results for all 30 activities and required failure scenarios. Verify fresh setup from README, saved records, demo flow, known limitations, and all six deliverables. **Output:** repository or ZIP and short demo. Final review before submission.

## 3. Assignment scope: all 30 activities

### Read-only insights (1–10), assignment §3
Each needs relevant data, calculated figures and dates, an explanation and actionable recommendations, with no invented missing information.
1. Today's due/overdue inbound deliveries, expected time and status.
2. Yesterday's receiving and dispatch compared to plan, including variance.
3. Outbound orders at risk of missing dispatch deadline and why.
4. Out-of-stock or below-minimum SKUs with available quantities.
5. Nearly-full storage zones with occupied and total bin capacity.
6. Ageing, slow-moving or near-expiry stock with age or expiry.
7. Stock-count discrepancies with expected and counted quantities.
8. Picking units per labour hour and pick accuracy.
9. Understaffed or overloaded shifts using workload and available staff.
10. Prioritised overdue work and operational risks for today.

### Actions (11–30), assignment §4
Every action needs missing details collected → preview → approval → mock-system call → saved change → reference ID and status; rejection leaves business data unchanged.
11. Schedule inbound dock appointment.
12. Assign unloading and goods-receipt task.
13. Record receipt discrepancy.
14. Create batch quality inspection task.
15. Assign putaway task.
16. Create reserve-to-picking-bin replenishment task.
17. Assign cycle-count task.
18. Raise stock adjustment request for verified discrepancy.
19. Request quarantine or disposal of damaged/expired stock.
20. Create bin or warehouse transfer request.
21. Create and assign picking task for an order.
22. Reprioritise an urgent outbound order in picking queue.
23. Assign packing and shipment verification task.
24. Schedule dispatch dock slot and loading task.
25. Record shipment handover.
26. Create return inspection and restocking task.
27. Request shift coverage or reassign work.
28. Raise maintenance or safety ticket.
29. Update, close or escalate an existing task with notes and owner.
30. Send a mock daily performance summary to operations manager.

## 4. Constraints and questions we must resolve
- **Required, not suggested:** two specialist agents plus coordinator; follow-ups; all 30 activities; fictional data and persistent mock integrations; approval for every action; specified validation, duplicate prevention, error handling, logs, safe key handling; all submission artifacts (§§2–8).
- **Suggested, not required:** individual tools and frameworks in §7; alternatives are allowed. No framework, model provider, MCP server, vector database or RAG system is mandated.
- **No scoring breakdown, deadline, preferred stack or budget appears in the supplied two-page PDF.** Ask the assessor/user if available.
- **Interpretation to validate:** the second transfer location supports transfer scenarios but does not grant the assistant general authority to act outside the managed warehouse (§§5–6). Define allowed transfer direction and effects before implementation.
- **Business rule questions:** time zone and meaning of “today”; near-full/ageing/slow-moving thresholds; shortage and accuracy formulas; what counts as work and staff capacity; order risk; which statuses are possible; approval expiry; mock summary recipient and contents. These are not fixed by the PDF; propose, document and validate.
- **Action semantics:** a request to adjust, quarantine, dispose or transfer is not automatically proof that physical stock has already changed. Agree which activities create requests versus directly change underlying stock, and what the mock system returns.
- **Integrity:** distinguish no change to business records on rejection from recording an approval-rejection audit event. Confirm chosen interpretation and document it.
- **Data/time:** decide a fixed demo clock or a strategy for regenerating dates so “today” and “yesterday” reliably match the seed data; document time zone.

## 5. Starting learning resources — provisional, not a committed stack
We have not selected Python, TypeScript, a provider or a framework. Links below are starting points, not a claim that everything is mandatory. Tutorials can drift as library versions change; check current docs. Model APIs may require keys or incur charges, even if a tutorial is free. Check costs before running anything; never commit keys or paste private data.

### Fundamentals and one-shot videos
1. [Hugging Face AI Agents Course](https://huggingface.co/learn/agents-course/) — structured hands-on introduction to agent concepts, tools and frameworks; requires some Python. Course, not a one-shot video.
2. [Microsoft AI Agents for Beginners](https://github.com/microsoft/ai-agents-for-beginners) — lessons, examples and videos covering agent patterns; investigate provider and Azure requirements before running samples.
3. [freeCodeCamp LangGraph full course video](https://www.youtube.com/watch?v=jGg_1h0qzaM) — about 3 hours according to [course announcement](https://www.freecodecamp.org/news/learn-langgraph-and-build-conversational-ai-with-python/); practice examples in [course repository](https://github.com/iamvaibhavmehra/LangGraph-Course-freeCodeCamp). Relevant if we choose LangGraph; demonstrates state and tools.
4. [LangGraph supervisor multi-agent video](https://www.youtube.com/watch?v=rwqGQEzXF-o) — specialist delegation; duration and exact current versions unverified. Compare the supervisor pattern with the assignment's coordinator.
5. [freeCodeCamp agentic AI using LangGraph announcement](https://www.freecodecamp.org/news/agentic-ai-using-langgraph-build-ai-agents-automate-workflows/) — links to a long approximately 24-hour hands-on course, including multi-agent and human review. Optional deep dive, not a prerequisite to watch in full.
6. [Build an AI coding agent in Python](https://www.freecodecamp.org/news/build-an-ai-coding-agent-in-python/) — article links to an approximately 2-hour course about agent loop and tool calling. Its coding-agent project is different from a warehouse assistant; learn mechanics, do not copy unrestricted execution.

### Short hands-on tutorials
7. [Build a Starbucks ordering agent with LangChain/LangGraph](https://www.freecodecamp.org/news/how-to-build-a-starbucks-ai-agent-with-langchain/) — TypeScript/NestJS project with structured inputs, tools, order persistence, conversation history and confirmation; useful analogue, not proof of secure approval or warehouse coverage.
8. [LangGraph human-in-the-loop documentation](https://docs.langchain.com/oss/python/deepagents/human-in-the-loop) — approval/rejection concepts. Uses Deep Agents; adapt to the framework chosen, and don't rely only on model instructions to protect writes.
9. [Multi-agent system with SQL and supervisor](https://seehiong.github.io/posts/2025/11/building-a-langgraph-multi-agent-system/) — written guide plus repo: coordinator and specialist read-oriented tools; not an approval-based warehouse app.
10. [LangGraph full-course notebooks](https://github.com/anshlambagit/LangGraph_Full_Course) — progressive examples of Pydantic, tools, router, state and human review. Repository links its video; verify dependencies/versions before using.

### Similar full projects and limitations
- [Inventory control agents](https://github.com/caitlin-leonard/inventory-control-agents) — closest domain-oriented code reference found: LangGraph triage/stock/purchase, deterministic safeguards, SQLite and dashboard. The README describes an offline deterministic default. It is a repository, not a step-by-step video, and does not claim to cover all 30 required activities or the exact manager approval flow. Inspect the implementation and tests before relying on it.
- [Warehouse inventory planning agent](https://github.com/ajay-ravipati/inventory-planning-agent) — conversational inventory analytics, SQLite, LangGraph and Streamlit; mainly helpful for the insight side, not full action coverage. The RAG components are not automatically needed for the assignment.
- [Enterprise agent platform](https://github.com/0xAgamy/enterprise_agent_platform) — commerce example with coordinator, warehouse agent and human review for reservations; broader stack and more infrastructure than this assignment. Repository, not a verified full guided tutorial; coverage and safety claims are its authors', not independently tested.
- [Multi-agent supply-chain automation](https://github.com/sonalisanjeevprabu18/multi-agent-supply-chain-automation.) — synthetic multi-warehouse inventory, transfers, multiple agents and simulated planning; a related repository rather than an exact guided tutorial. More complex and not equivalent to this assignment.

No exact complete video tutorial verified for the assignment's 30 activities and approval requirements. We can search again after the stack and time budget are chosen. These resources were identified from public descriptions; they were not run or audited. Review licences and repository code before reuse, and observe assignment rules for outside/AI-generated work.

### Proposed practice ladder — subject to your permission
1. **Tool calling:** a model selects a simple read-only `get_stock` function; the program validates arguments and returns fixture data. Learn tools and structured output.
2. **Deterministic insight:** calculate available stock and low-stock SKUs from a small table; show dates and explain empty or missing data.
3. **Approval and persistence:** preview a mock task; approve or reject; save only approved work and test repeat requests.
4. **Coordinator and context:** route to a read specialist or action specialist; follow up on a specific low-stock SKU; ask when ambiguous.
5. **Capstone practice:** adapt or independently rebuild a small, permitted subset from a related repository, then articulate what it lacks compared with the assignment. Only if time allows.

## 6. Submission checklist from §8
1. Requirements, assumptions and implementation plan.
2. Architecture diagram, agent roles, workflows and tool/API contracts.
3. Runnable code, sample data and setup README.
4. Tests/results for all 30 activities, including missing data, denied approval, tool failure and duplicate requests.
5. AI usage evidence: prompts, generated work, reviews and fixes.
6. Short demonstration of insights-to-action and known limitations.
