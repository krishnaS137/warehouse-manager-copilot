import React, { useEffect } from "react";
import {
  Activity,
  Database,
  Mail,
  MessageSquareText,
  Plus,
  ShieldCheck,
  Warehouse,
  X,
} from "lucide-react";
import { NAV_ITEMS, SAFETY_BOUNDARIES } from "../constants/warehouse.js";

const NAV_ICONS = {
  chat: MessageSquareText,
  insights: Activity,
  records: Database,
  outbox: Mail,
  audit: ShieldCheck,
};

/**
 * Persistent left operations rail on desktop and accessible slide-over drawer on narrow screens.
 */
export default function Sidebar({
  tab,
  onSelectTab,
  conversations,
  convId,
  onSelectConversation,
  onNewConversation,
  hasPendingPreview,
  busy,
  mobileOpen,
  onCloseMobile,
}) {
  useEffect(() => {
    if (!mobileOpen) return;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onCloseMobile();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileOpen, onCloseMobile]);

  function handleTabPick(nextTab) {
    onSelectTab(nextTab);
    onCloseMobile();
  }

  function handleConversationPick(cid) {
    onSelectConversation(cid);
    onCloseMobile();
  }

  return (
    <>
      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          aria-hidden="true"
          onClick={onCloseMobile}
        />
      )}
      <aside
        id="ops-sidebar"
        className={`sidebar ${mobileOpen ? "is-open" : ""}`}
        aria-label="Operations Sidebar"
      >
        <div className="brand-row">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">
              <Warehouse size={19} strokeWidth={2} />
            </div>
            <div className="brand-copy">
              <div className="brand-title">Warehouse Copilot</div>
              <div className="brand-sub">Facility WH-01</div>
            </div>
          </div>
          <button
            type="button"
            className="sidebar-close-btn"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <nav className="nav-list" aria-label="Main Navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = NAV_ICONS[item.id] || Activity;
            const isActive = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                className={`nav-btn ${isActive ? "active" : ""}`}
                aria-current={isActive ? "page" : undefined}
                onClick={() => handleTabPick(item.id)}
              >
                <span className="nav-btn-label">
                  <Icon size={17} strokeWidth={1.9} aria-hidden="true" className="nav-icon" />
                  <span>{item.label}</span>
                </span>
                {item.id === "chat" && hasPendingPreview && (
                  <span
                    className="dot-warn"
                    title="Approval Pending"
                    aria-label="Approval Pending"
                  />
                )}
              </button>
            );
          })}
        </nav>

        <div className="sidebar-section">
          <div className="section-head">
            <span>Conversations</span>
            <button
              type="button"
              className="rail-mini-btn"
              onClick={() => {
                onNewConversation();
                onCloseMobile();
              }}
              disabled={hasPendingPreview || busy}
              title={hasPendingPreview ? "Resolve pending approval first" : "Start a new conversation"}
            >
              <Plus size={13} strokeWidth={2.2} aria-hidden="true" />
              <span>New</span>
            </button>
          </div>

          <div className="conv-list" role="list" aria-label="Recent conversations">
            {conversations.length === 0 ? (
              <div className="conv-empty">No saved sessions yet</div>
            ) : (
              conversations.slice(0, 8).map((c) => {
                const active = c.conversation_id === convId;
                return (
                  <button
                    key={c.conversation_id}
                    type="button"
                    role="listitem"
                    className={`conv-item ${active ? "active" : ""}`}
                    onClick={() => handleConversationPick(c.conversation_id)}
                    disabled={busy}
                    aria-current={active ? "true" : undefined}
                  >
                    <span className="conv-dot" aria-hidden="true" />
                    <span className="mono conv-id">{c.conversation_id}</span>
                  </button>
                );
              })
            )}
          </div>
        </div>

        <div className="guard-box">
          <div className="guard-title">
            <ShieldCheck size={14} strokeWidth={2} aria-hidden="true" />
            <span>Safety Boundaries</span>
          </div>
          <ul>
            {SAFETY_BOUNDARIES.map((rule) => (
              <li key={rule}>{rule}</li>
            ))}
          </ul>
        </div>
      </aside>
    </>
  );
}
