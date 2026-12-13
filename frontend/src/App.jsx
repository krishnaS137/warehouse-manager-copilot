import React, { useEffect, useRef, useState } from "react";

const STARTER_PROMPTS = [
  { label: "Morning Briefing", code: "INS-10", text: "What should I address first today?" },
  { label: "Low Stock & Bins", code: "INS-04", text: "Which picking bins are low on stock?" },
  { label: "Inbound Deliveries", code: "INS-01", text: "How many inbound deliveries are due or overdue today?" },
  { label: "At-Risk Orders", code: "INS-03", text: "Which outbound orders are at risk of missing dispatch deadlines?" },
  { label: "Shift Staffing", code: "INS-09", text: "Are any shifts understaffed or overloaded?" },
  { label: "Ageing & Expiry", code: "INS-06", text: "Which stock is ageing, slow-moving, or nearing expiry?" },
];

const INSIGHT_LABELS = {
  "INS-01": "Inbound Deliveries",
  "INS-02": "Yesterday vs Plan",
  "INS-03": "At-Risk Outbound Orders",
  "INS-04": "Low SKUs & Pick Bins",
  "INS-05": "Zone Storage Capacity",
  "INS-06": "Ageing & Expiry Stock",
  "INS-07": "Cycle Count Discrepancies",
  "INS-08": "Picking Efficiency",
  "INS-09": "Shift Staffing & Workload",
  "INS-10": "Operational Priorities",
};

const RECORD_KINDS = [
  { id: "task", label: "Tasks" },
  { id: "ticket", label: "Tickets" },
  { id: "order", label: "Outbound Orders" },
  { id: "delivery", label: "Inbound Deliveries" },
  { id: "appointment", label: "Dock Appointments" },
  { id: "dispatch_slot", label: "Dispatch Slots" },
  { id: "handover", label: "Handovers" },
  { id: "adjustment", label: "Adjustments" },
  { id: "disposal", label: "Quarantine / Disposal" },
  { id: "transfer", label: "Transfers" },
  { id: "count", label: "Cycle Counts" },
  { id: "discrepancy", label: "Discrepancies" },
  { id: "return", label: "Returns" },
  { id: "sku", label: "SKU Inventory" },
  { id: "bin", label: "Bins" },
  { id: "staff", label: "Staff Roster" },
];

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail?.reason || data?.detail || "Request failed");
  }
  return data;
}

function formatTextBlocks(text) {
  if (!text) return null;
  return text.split("\n").map((line, i) => {
    const trimmed = line.trim();
    if (!trimmed) return <div key={i} className="spacer" />;
    const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((seg, j) => {
      if (seg.startsWith("**") && seg.endsWith("**")) {
        return <strong key={j}>{seg.slice(2, -2)}</strong>;
      }
      if (seg.startsWith("`") && seg.endsWith("`")) {
        return <code key={j} className="inline-code">{seg.slice(1, -1)}</code>;
      }
      return seg;
    });
    if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      return <div key={i} className="md-bullet">{parts}</div>;
    }
    return <p key={i} className="md-line">{parts}</p>;
  });
}

function DataTable({ rows }) {
  if (!rows || rows.length === 0) {
    return <div className="empty-box">No records found for this selection.</div>;
  }
  const cols = Object.keys(rows[0]).filter((c) => c !== "lines" && c !== "detail_json");
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            {cols.map((c) => <th key={c}>{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, idx) => (
            <tr key={idx}>
              {cols.map((c) => {
                const val = r[c];
                const display = val === null || val === undefined
                  ? "—"
                  : typeof val === "object"
                    ? JSON.stringify(val)
                    : String(val);
                const isStatus = c === "status" || c === "priority" || c === "severity" || c === "stock_status";
                return (
                  <td key={c} className={c.endsWith("_id") ? "mono" : ""}>
                    {isStatus ? <StatusPill value={display} /> : display}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StatusPill({ value }) {
  const v = String(value || "").toUpperCase();
  let tone = "neutral";
  if (["OK", "DONE", "APPROVED", "PASS", "FULFILLED", "DISPATCHED", "RECEIVED", "COMPLETED", "AVAILABLE", "ON_SHIFT", "SENT", "COMMITTED"].includes(v)) {
    tone = "ok";
  } else if (["PENDING", "WARNING", "OPEN", "IN_PROGRESS", "PICKING", "PACKING", "SCHEDULED", "MEDIUM", "HIGH", "PARTIAL", "UNASSESSED"].includes(v)) {
    tone = "warn";
  } else if (["CRITICAL", "URGENT", "OVERLOADED", "UNDERSTAFFED", "FAIL", "EXPIRED", "REFUSED", "REJECTED", "BLOCKED", "ESCALATED", "WRITE_FAILED"].includes(v)) {
    tone = "danger";
  }
  return <span className={`pill pill-${tone}`}>{value}</span>;
}

export default function App() {
  const [tab, setTab] = useState("chat");
  const [health, setHealth] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [convId, setConvId] = useState(() => localStorage.getItem("wh_conv_id") || "");
  const [turns, setTurns] = useState([]);
  const [preview, setPreview] = useState(null);
  const [editMode, setEditMode] = useState(false);
  const [editFields, setEditFields] = useState({});
  const [rawEditMode, setRawEditMode] = useState(false);
  const [editJson, setEditJson] = useState("");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const [pulse, setPulse] = useState({ priorities: 0, overdue: 0, atRisk: 0, lowBins: 0 });
  const [recordKind, setRecordKind] = useState("task");
  const [records, setRecords] = useState([]);
  const [outbox, setOutbox] = useState([]);
  const [audit, setAudit] = useState([]);
  const [insightCode, setInsightCode] = useState("INS-10");
  const [insightData, setInsightData] = useState(null);
  const [showRawJson, setShowRawJson] = useState(false);
  const transcriptEndRef = useRef(null);

  function showNotice(type, text) {
    setToast({ type, text });
  }

  async function refreshPulse() {
    try {
      const [i10, i1, i3, i4] = await Promise.all([
        api("/api/insights/INS-10"),
        api("/api/insights/INS-01"),
        api("/api/insights/INS-03"),
        api("/api/insights/INS-04"),
      ]);
      setPulse({
        priorities: i10?.items?.length || 0,
        overdue: i1?.metrics?.overdue || 0,
        atRisk: i3?.metrics?.at_risk_count || 0,
        lowBins: i4?.metrics?.low_pick_bins || 0,
      });
    } catch {
      // keep silent if DB not yet seeded
    }
  }

  async function loadConversation(cid) {
    const data = await api(`/api/conversations/${cid}`);
    localStorage.setItem("wh_conv_id", cid);
    setConvId(cid);
    setTurns(data.turns || []);
    setPreview(data.pending_preview || null);
    setEditMode(false);
  }

  async function refreshConversations() {
    try {
      const d = await api("/api/conversations");
      setConversations(d.conversations || []);
    } catch {
      // ignore
    }
  }

  async function initConversation(forceNew = false) {
    let cid = forceNew ? "" : convId;
    if (cid) {
      try {
        await loadConversation(cid);
        await refreshConversations();
        return;
      } catch {
        cid = "";
      }
    }
    const created = await api("/api/conversations", { method: "POST" });
    await loadConversation(created.conversation_id);
    await refreshConversations();
  }

  useEffect(() => {
    api("/api/health").then(setHealth).catch(() => {});
    initConversation(false);
    refreshPulse();
  }, []);

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, preview, busy]);

  useEffect(() => {
    setShowRawJson(false);
    if (tab === "records") api(`/api/records/${recordKind}`).then((d) => setRecords(d.records || [])).catch((e) => showNotice("error", e.message));
    if (tab === "outbox") api("/api/outbox").then((d) => setOutbox(d.messages || [])).catch((e) => showNotice("error", e.message));
    if (tab === "audit") api("/api/audit").then((d) => setAudit(d.events || [])).catch((e) => showNotice("error", e.message));
    if (tab === "insights") api(`/api/insights/${insightCode}`).then(setInsightData).catch((e) => showNotice("error", e.message));
  }, [tab, recordKind, insightCode]);

  async function sendChat(text) {
    if (!text.trim() || preview || busy) return;
    setBusy(true);
    setToast(null);
    // Optimistically show manager message
    setTurns((prev) => [...prev, { turn_no: prev.length + 1, role: "MANAGER", text }]);
    setInput("");
    try {
      const res = await api(`/api/conversations/${convId}/messages`, {
        method: "POST",
        body: JSON.stringify({ message: text }),
      });
      await loadConversation(convId);
      if (res.preview) setPreview(res.preview);
      await refreshConversations();
    } catch (e) {
      showNotice("error", e.message);
      await loadConversation(convId).catch(() => {});
    } finally {
      setBusy(false);
    }
  }

  async function handleApprove() {
    if (!preview || busy) return;
    setBusy(true);
    setToast(null);
    try {
      const res = await api(`/api/previews/${preview.preview_id}/approve`, {
        method: "POST",
        body: JSON.stringify({ expected_content_hash: preview.content_hash }),
      });
      if (res.status === "committed") {
        setPreview(null);
        setEditMode(false);
        showNotice("success", `Action committed safely — Reference ID: ${res.result_ref}`);
        await loadConversation(convId);
        await refreshConversations();
        refreshPulse();
      } else if (res.status === "stale") {
        await loadConversation(convId);
        if (res.fresh_preview) setPreview(res.fresh_preview);
        showNotice("warn", `Refused because warehouse state changed: ${res.reason}`);
      } else {
        showNotice("error", res.reason || `Outcome: ${res.status}`);
      }
    } catch (e) {
      showNotice("error", e.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleReject() {
    if (!preview || busy) return;
    setBusy(true);
    try {
      await api(`/api/previews/${preview.preview_id}/reject`, {
        method: "POST",
        body: JSON.stringify({ expected_content_hash: preview.content_hash, reason: "Rejected in UI" }),
      });
      setPreview(null);
      setEditMode(false);
      showNotice("info", "Proposal rejected. Zero business records were modified.");
      await loadConversation(convId);
      await refreshConversations();
    } catch (e) {
      showNotice("error", e.message);
    } finally {
      setBusy(false);
    }
  }

  function startEdit() {
    setEditFields({ ...(preview?.payload || {}) });
    setEditJson(JSON.stringify(preview?.payload || {}, null, 2));
    setRawEditMode(false);
    setEditMode(true);
  }

  async function handleSaveEdit() {
    if (!preview || busy) return;
    setBusy(true);
    try {
      const patch = rawEditMode ? JSON.parse(editJson) : editFields;
      const res = await api(`/api/previews/${preview.preview_id}/edit`, {
        method: "POST",
        body: JSON.stringify({ expected_content_hash: preview.content_hash, edit_patch: patch }),
      });
      setPreview(res.preview);
      setEditMode(false);
      showNotice("info", `Revised preview ${res.preview.preview_id} created. Review and approve below.`);
    } catch (e) {
      showNotice("error", `Edit validation failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">WH</div>
          <div>
            <div className="brand-title">Warehouse Copilot</div>
            <div className="brand-sub">Facility WH-01 · Local Ops</div>
          </div>
        </div>

        <nav className="nav-list" aria-label="Main Navigation">
          {[
            { id: "chat", label: "Copilot Chat" },
            { id: "insights", label: "Live Insights (10)" },
            { id: "records", label: "Warehouse Records" },
            { id: "outbox", label: "Mock Outbox" },
            { id: "audit", label: "Audit Trace" },
          ].map((item) => (
            <button
              key={item.id}
              className={`nav-btn ${tab === item.id ? "active" : ""}`}
              onClick={() => setTab(item.id)}
            >
              <span>{item.label}</span>
              {item.id === "chat" && preview && <span className="dot-warn" title="Approval Pending" />}
            </button>
          ))}
        </nav>

        <div className="sidebar-section">
          <div className="section-head">
            <span>Conversations</span>
            <button className="mini-btn" onClick={() => initConversation(true)} disabled={Boolean(preview) || busy}>
              + New
            </button>
          </div>
          <div className="conv-list">
            {conversations.slice(0, 8).map((c) => (
              <button
                key={c.conversation_id}
                className={`conv-item ${c.conversation_id === convId ? "active" : ""}`}
                onClick={() => loadConversation(c.conversation_id)}
                disabled={busy}
              >
                <span className="mono">{c.conversation_id}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="guard-box">
          <div className="guard-title">Safety Boundaries</div>
          <ul>
            <li>Read-only Insights Agent</li>
            <li>Human UI Approval Gate</li>
            <li>Deterministic Code Math</li>
            <li>WH-01 + WH-02 Transfers</li>
          </ul>
        </div>
      </aside>

      <div className="workspace">
        <header className="header-bar">
          <div className="pulse-strip">
            <button className="pulse-chip" onClick={() => { setTab("insights"); setInsightCode("INS-10"); }}>
              <span className="pulse-num">{pulse.priorities}</span>
              <span className="pulse-lbl">Priority Risks</span>
            </button>
            <button className="pulse-chip" onClick={() => { setTab("insights"); setInsightCode("INS-01"); }}>
              <span className="pulse-num">{pulse.overdue}</span>
              <span className="pulse-lbl">Overdue Inbound</span>
            </button>
            <button className="pulse-chip" onClick={() => { setTab("insights"); setInsightCode("INS-03"); }}>
              <span className="pulse-num">{pulse.atRisk}</span>
              <span className="pulse-lbl">At-Risk Orders</span>
            </button>
            <button className="pulse-chip" onClick={() => { setTab("insights"); setInsightCode("INS-04"); }}>
              <span className="pulse-num">{pulse.lowBins}</span>
              <span className="pulse-lbl">Low Pick Bins</span>
            </button>
          </div>
          {health && (
            <div className="clock-pill" title={`Server instant: ${health.as_of}`}>
              <span className="status-dot" />
              <span>IST Date: <strong>{health.business_date}</strong></span>
            </div>
          )}
        </header>

        {toast && (
          <div className={`toast toast-${toast.type}`} role="status">
            <span>{toast.text}</span>
            <button className="toast-close" onClick={() => setToast(null)} aria-label="Dismiss">×</button>
          </div>
        )}

        {tab === "chat" && (
          <main className="chat-stage">
            <div className="transcript-area">
              {turns.length === 0 ? (
                <div className="empty-hero">
                  <h2>Good shift, Manager.</h2>
                  <p>
                    Ask operational questions across inbound, stock, zones, picking, and staffing — or request any action.
                    Every business write waits for your explicit preview approval.
                  </p>
                  <div className="starter-grid">
                    {STARTER_PROMPTS.map((s) => (
                      <button
                        key={s.code}
                        className="starter-card"
                        disabled={Boolean(preview) || busy}
                        onClick={() => sendChat(s.text)}
                      >
                        <span className="starter-code">{s.code}</span>
                        <strong>{s.label}</strong>
                        <span>{s.text}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="messages">
                  {turns.map((t) => (
                    <div key={t.turn_no} className={`msg-row ${t.role === "MANAGER" ? "row-user" : "row-ai"}`}>
                      <div className={`msg-bubble ${t.role === "MANAGER" ? "bubble-user" : "bubble-ai"}`}>
                        <div className="msg-meta">
                          <span>{t.role === "MANAGER" ? "Warehouse Manager" : "Copilot"}</span>
                          {t.created_at && <span className="mono">{t.created_at.slice(11, 19)}Z</span>}
                        </div>
                        <div className="msg-body">{formatTextBlocks(t.text)}</div>
                      </div>
                    </div>
                  ))}
                  {busy && (
                    <div className="msg-row row-ai">
                      <div className="msg-bubble bubble-ai thinking">
                        <span className="pulse-dot" /> Analyzing warehouse records and validating constraints…
                      </div>
                    </div>
                  )}
                  <div ref={transcriptEndRef} />
                </div>
              )}
            </div>

            {preview && (
              <section className="approval-dock" aria-label="Pending Action Preview">
                <div className="approval-head">
                  <div>
                    <span className="act-badge">{preview.action_code}</span>
                    <strong>Action Preview Gate</strong>
                    <span className="mono muted"> · {preview.preview_id} · #{preview.content_hash.slice(0, 8)}</span>
                  </div>
                  <StatusPill value={preview.status} />
                </div>

                <p className="approval-summary">{preview.summary}</p>

                {preview.warnings?.length > 0 && (
                  <div className="warn-box">
                    {preview.warnings.map((w, i) => <div key={i}>Warning: {w}</div>)}
                  </div>
                )}

                {preview.effects?.length > 0 && (
                  <ul className="effects-list">
                    {preview.effects.map((ef, i) => <li key={i}>{ef}</li>)}
                  </ul>
                )}

                {!editMode ? (
                  <>
                    <div className="kv-grid">
                      {Object.entries(preview.payload || {}).map(([k, v]) => (
                        <div key={k} className="kv-item">
                          <span className="kv-key">{k}</span>
                          <span className="kv-val mono">{typeof v === "object" ? JSON.stringify(v) : String(v)}</span>
                        </div>
                      ))}
                    </div>
                    <div className="approval-actions">
                      <button className="btn-approve" onClick={handleApprove} disabled={busy}>Approve & Execute</button>
                      <button className="btn-secondary" onClick={startEdit} disabled={busy}>Edit Proposal</button>
                      <button className="btn-reject" onClick={handleReject} disabled={busy}>Reject</button>
                    </div>
                  </>
                ) : (
                  <div className="edit-panel">
                    <div className="edit-head">
                      <strong>Edit Proposed Fields</strong>
                      <button className="mini-btn" onClick={() => setRawEditMode((v) => !v)}>
                        {rawEditMode ? "Switch to Form" : "Switch to JSON"}
                      </button>
                    </div>
                    {!rawEditMode ? (
                      <div className="edit-form">
                        {Object.entries(editFields).map(([k, v]) => (
                          <label key={k} className="field-row">
                            <span>{k}</span>
                            <input
                              value={typeof v === "object" && v !== null ? JSON.stringify(v) : (v ?? "")}
                              onChange={(e) => {
                                const raw = e.target.value;
                                const orig = preview.payload[k];
                                let nextVal = raw;
                                if (typeof orig === "number" && raw !== "" && !Number.isNaN(Number(raw))) {
                                  nextVal = Number(raw);
                                } else if (typeof orig === "boolean") {
                                  nextVal = raw === "true";
                                } else if (typeof orig === "object" && orig !== null) {
                                  try { nextVal = JSON.parse(raw); } catch { nextVal = raw; }
                                }
                                setEditFields((prev) => ({ ...prev, [k]: nextVal }));
                              }}
                            />
                          </label>
                        ))}
                      </div>
                    ) : (
                      <textarea rows={6} className="json-editor" value={editJson} onChange={(e) => setEditJson(e.target.value)} />
                    )}
                    <div className="approval-actions">
                      <button className="btn-primary" onClick={handleSaveEdit} disabled={busy}>Save Revised Preview</button>
                      <button className="btn-secondary" onClick={() => setEditMode(false)} disabled={busy}>Cancel</button>
                    </div>
                  </div>
                )}
              </section>
            )}

            <form className="composer-bar" onSubmit={(e) => { e.preventDefault(); sendChat(input); }}>
              <input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={
                  preview
                    ? "Chat locked — Approve, Edit, or Reject the pending preview above."
                    : "Ask any insight or request an action (e.g., 'Assign replenishment for SKU-1008 to Ravi')…"
                }
                disabled={Boolean(preview) || busy}
              />
              <button type="submit" className="btn-primary" disabled={Boolean(preview) || busy || !input.trim()}>
                {busy ? "Working…" : "Send"}
              </button>
            </form>
          </main>
        )}

        {tab === "insights" && (
          <main className="panel-card">
            <div className="panel-toolbar">
              <div>
                <h2>Deterministic Insights (No-AI Read Mode)</h2>
                <p className="muted">Computed directly by Python & SQLite; remains fully available even during LLM outages.</p>
              </div>
              <div className="toolbar-controls">
                <select value={insightCode} onChange={(e) => setInsightCode(e.target.value)}>
                  {Object.entries(INSIGHT_LABELS).map(([code, lbl]) => (
                    <option key={code} value={code}>{code} · {lbl}</option>
                  ))}
                </select>
                <button className="mini-btn" onClick={() => setShowRawJson((v) => !v)}>
                  {showRawJson ? "Table View" : "Raw JSON"}
                </button>
              </div>
            </div>

            {insightData && (
              <>
                <div className="insight-meta-bar">
                  <StatusPill value={insightData.status} />
                  <span>As of: <strong className="mono">{insightData.as_of}</strong></span>
                  <span>Rule: {insightData.rule_description}</span>
                </div>
                {insightData.missing?.length > 0 && (
                  <div className="warn-box">
                    <strong>Missing / Unassessed Notes:</strong>
                    {insightData.missing.map((m, i) => <div key={i}>• {m}</div>)}
                  </div>
                )}
                {insightData.recommendations?.length > 0 && (
                  <div className="rec-strip">
                    {insightData.recommendations.map((rec, i) => (
                      <div key={i} className="rec-card">
                        <span className="act-badge">{rec.action_code}</span>
                        <span>{rec.reason}</span>
                      </div>
                    ))}
                  </div>
                )}
                {showRawJson ? (
                  <pre className="json-view">{JSON.stringify(insightData, null, 2)}</pre>
                ) : (
                  <DataTable rows={insightData.items} />
                )}
              </>
            )}
          </main>
        )}

        {tab === "records" && (
          <main className="panel-card">
            <div className="panel-toolbar">
              <div>
                <h2>Warehouse Records ({records.length})</h2>
                <p className="muted">Live persisted SQLite state across ERP/OMS, WMS, TMS/HR, and Task Desk.</p>
              </div>
              <div className="toolbar-controls">
                <select value={recordKind} onChange={(e) => setRecordKind(e.target.value)}>
                  {RECORD_KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
                </select>
                <button className="mini-btn" onClick={() => setShowRawJson((v) => !v)}>
                  {showRawJson ? "Table View" : "Raw JSON"}
                </button>
              </div>
            </div>
            {showRawJson ? <pre className="json-view">{JSON.stringify(records, null, 2)}</pre> : <DataTable rows={records} />}
          </main>
        )}

        {tab === "outbox" && (
          <main className="panel-card">
            <div className="panel-toolbar">
              <div>
                <h2>Mock Notification Outbox ({outbox.length})</h2>
                <p className="muted">Simulated assignee notices, daily summaries, and supplier/carrier drafts — nothing is sent externally.</p>
              </div>
            </div>
            {outbox.length === 0 ? (
              <div className="empty-box">No mock messages have been sent yet.</div>
            ) : (
              <div className="outbox-grid">
                {outbox.map((m) => (
                  <article key={m.msg_id} className="outbox-card">
                    <div className="outbox-head">
                      <span className="act-badge">{m.msg_kind}</span>
                      <span className="mono">{m.msg_id} → {m.recipient_id}</span>
                      <StatusPill value={m.status} />
                    </div>
                    <h3>{m.subject}</h3>
                    <pre className="outbox-body">{m.body}</pre>
                    <div className="outbox-foot mono muted">
                      Ref: {m.linked_ref || "—"} · Corr: {m.correlation_id} · {m.created_at}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </main>
        )}

        {tab === "audit" && (
          <main className="panel-card">
            <div className="panel-toolbar">
              <div>
                <h2>Audit & Correlation Trace ({audit.length})</h2>
                <p className="muted">Append-only trace of model calls, tool invocations, previews, approvals, rejections, and commits.</p>
              </div>
              <button className="mini-btn" onClick={() => setShowRawJson((v) => !v)}>
                {showRawJson ? "Table View" : "Raw JSON"}
              </button>
            </div>
            {showRawJson ? <pre className="json-view">{JSON.stringify(audit, null, 2)}</pre> : <DataTable rows={audit} />}
          </main>
        )}
      </div>
    </div>
  );
}
