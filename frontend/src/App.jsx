import React, { useCallback, useEffect, useState } from "react";
import { api } from "./api/client.js";
import AuditView from "./components/AuditView.jsx";
import ChatWorkspace from "./components/ChatWorkspace.jsx";
import InsightsView from "./components/InsightsView.jsx";
import OutboxView from "./components/OutboxView.jsx";
import PulseHeader from "./components/PulseHeader.jsx";
import RecordsView from "./components/RecordsView.jsx";
import Sidebar from "./components/Sidebar.jsx";
import ToastBanner from "./components/ToastBanner.jsx";

export default function App() {
  const [tab, setTab] = useState("chat");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [health, setHealth] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [convId, setConvId] = useState(() => localStorage.getItem("wh_conv_id") || "");
  const [turns, setTurns] = useState([]);
  const [preview, setPreview] = useState(null);
  const [editMode, setEditMode] = useState(false);
  const [editPrompt, setEditPrompt] = useState("");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const [pulse, setPulse] = useState({ priorities: 0, overdue: 0, atRisk: 0, lowBins: 0 });
  const [recordKind, setRecordKind] = useState("task");
  const [records, setRecords] = useState([]);
  const [outbox, setOutbox] = useState([]);
  const [audit, setAudit] = useState([]);
  const [auditEntityNames, setAuditEntityNames] = useState({});
  const [insightCode, setInsightCode] = useState("INS-10");
  const [insightData, setInsightData] = useState(null);
  const [showRawJson, setShowRawJson] = useState(false);

  const showNotice = useCallback((type, text) => {
    setToast({ type, text });
  }, []);

  const refreshPulse = useCallback(async () => {
    try {
      const data = await api("/api/pulse");
      setPulse({
        priorities: data?.priorities || 0,
        overdue: data?.overdue || 0,
        atRisk: data?.atRisk || 0,
        lowBins: data?.lowBins || 0,
      });
    } catch {
      // Keep silent if DB is not yet seeded
    }
  }, []);

  const loadConversation = useCallback(async (cid) => {
    const data = await api(`/api/conversations/${cid}`);
    localStorage.setItem("wh_conv_id", cid);
    setConvId(cid);
    setTurns(data.turns || []);
    setPreview(data.pending_preview || null);
    setEditMode(false);
  }, []);

  const refreshConversations = useCallback(async () => {
    try {
      const d = await api("/api/conversations");
      setConversations(d.conversations || []);
    } catch {
      // Ignore transient sidebar refresh errors
    }
  }, []);

  const initConversation = useCallback(
    async (forceNew = false) => {
      let cid = forceNew ? "" : localStorage.getItem("wh_conv_id") || "";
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
    },
    [loadConversation, refreshConversations]
  );

  useEffect(() => {
    Promise.all([
      api("/api/health").then(setHealth).catch(() => {}),
      initConversation(false).catch((e) => showNotice("error", e.message)),
      refreshPulse(),
    ]);
  }, [initConversation, refreshPulse, showNotice]);

  useEffect(() => {
    setShowRawJson(false);
    if (tab === "records") {
      api(`/api/records/${recordKind}`)
        .then((d) => setRecords(d.records || []))
        .catch((e) => showNotice("error", e.message));
    } else if (tab === "outbox") {
      api("/api/outbox")
        .then((d) => setOutbox(d.messages || []))
        .catch((e) => showNotice("error", e.message));
    } else if (tab === "audit") {
      api("/api/audit")
        .then((d) => {
          setAudit(d.events || []);
          setAuditEntityNames(d.entity_names || {});
        })
        .catch((e) => showNotice("error", e.message));
    } else if (tab === "insights") {
      api(`/api/insights/${insightCode}`)
        .then(setInsightData)
        .catch((e) => showNotice("error", e.message));
    }
  }, [tab, recordKind, insightCode, showNotice]);

  async function sendChat(text) {
    if (!text.trim() || preview || busy) return;
    setBusy(true);
    setToast(null);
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
    setEditPrompt("");
    setEditMode(true);
  }

  async function handleSaveEdit() {
    if (!preview || busy || !editPrompt.trim()) return;
    setBusy(true);
    setToast(null);
    try {
      const res = await api(`/api/previews/${preview.preview_id}/revise`, {
        method: "POST",
        body: JSON.stringify({
          expected_content_hash: preview.content_hash,
          instruction: editPrompt.trim(),
        }),
      });
      setEditMode(false);
      setEditPrompt("");
      if (res.status === "superseded" && res.preview) {
        setPreview(res.preview);
        await loadConversation(convId);
        showNotice("info", "Proposal updated. Please review and approve below.");
      } else if (res.status === "returned_to_chat") {
        setPreview(null);
        await loadConversation(convId);
        showNotice("info", "Returned to chat with suggestions so you can decide how to proceed.");
      } else {
        showNotice("warn", res.reason || "Could not process that edit request.");
      }
      await refreshConversations();
    } catch (e) {
      showNotice("error", `Edit request failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  }

  function handleSelectInsightFromHeader(code) {
    setTab("insights");
    setInsightCode(code);
  }

  return (
    <div className="app-shell">
      <a href="#main-workspace" className="skip-link">
        Skip to main content
      </a>

      <Sidebar
        tab={tab}
        onSelectTab={setTab}
        conversations={conversations}
        convId={convId}
        onSelectConversation={loadConversation}
        onNewConversation={() => initConversation(true)}
        hasPendingPreview={Boolean(preview)}
        busy={busy}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      <div className="workspace">
        <PulseHeader
          pulse={pulse}
          health={health}
          onSelectInsight={handleSelectInsightFromHeader}
          onOpenMobileNav={() => setMobileNavOpen(true)}
          mobileNavOpen={mobileNavOpen}
        />

        <ToastBanner toast={toast} onDismiss={() => setToast(null)} />

        {tab === "chat" && (
          <ChatWorkspace
            turns={turns}
            preview={preview}
            editMode={editMode}
            editPrompt={editPrompt}
            input={input}
            busy={busy}
            onChangeInput={setInput}
            onSendChat={sendChat}
            onApprove={handleApprove}
            onReject={handleReject}
            onStartEdit={startEdit}
            onCancelEdit={() => setEditMode(false)}
            onChangeEditPrompt={setEditPrompt}
            onSaveEdit={handleSaveEdit}
          />
        )}

        {tab === "insights" && (
          <InsightsView
            insightCode={insightCode}
            insightData={insightData}
            showRawJson={showRawJson}
            onSelectCode={setInsightCode}
            onToggleRawJson={() => setShowRawJson((v) => !v)}
          />
        )}

        {tab === "records" && (
          <RecordsView
            recordKind={recordKind}
            records={records}
            showRawJson={showRawJson}
            onSelectKind={setRecordKind}
            onToggleRawJson={() => setShowRawJson((v) => !v)}
          />
        )}

        {tab === "outbox" && <OutboxView outbox={outbox} />}

        {tab === "audit" && (
          <AuditView
            audit={audit}
            entityNames={auditEntityNames}
            showRawJson={showRawJson}
            onToggleRawJson={() => setShowRawJson((v) => !v)}
          />
        )}
      </div>
    </div>
  );
}
