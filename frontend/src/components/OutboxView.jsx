import React from "react";
import { MailCheck, UserRound } from "lucide-react";
import { humanizeOutboxMessage } from "../utils/humanize.js";
import StatusPill from "./StatusPill.jsx";

/**
 * Simulated notification outbox displaying readable recipient names, formatted notices,
 * daily summaries, and supplier/carrier drafts.
 */
export default function OutboxView({ outbox }) {
  return (
    <main id="main-workspace" className="panel-card">
      <div className="panel-toolbar">
        <div>
          <h1>
            Mock Notification Outbox <span className="count-pill mono">{outbox.length}</span>
          </h1>
          <p className="muted">
            Simulated assignee notices, daily summaries, and supplier/carrier drafts — nothing is sent externally.
          </p>
        </div>
      </div>

      {outbox.length === 0 ? (
        <div className="empty-box">
          <MailCheck size={20} strokeWidth={1.75} aria-hidden="true" className="empty-box-icon" />
          <p>No mock messages have been sent yet.</p>
        </div>
      ) : (
        <div className="outbox-grid">
          {outbox.map((rawMsg) => {
            const m = humanizeOutboxMessage(rawMsg);
            return (
              <article key={m.msg_id} className="outbox-card">
                <div className="outbox-head">
                  <div className="outbox-head-left">
                    <span className="act-badge">{m.kindLabel}</span>
                    <span className="outbox-recipient">
                      <UserRound size={13} strokeWidth={2} aria-hidden="true" />
                      <span>To: <strong>{m.recipientDisplay}</strong></span>
                    </span>
                  </div>
                  <StatusPill value={m.status} />
                </div>

                <h2>{m.subjectDisplay}</h2>
                <pre className="outbox-body">{m.bodyDisplay}</pre>

                <div className="outbox-foot muted">
                  <span>{m.timeDisplay}</span>
                  {m.recipient_email && <span>{m.recipient_email}</span>}
                  {m.linked_ref && <span className="mono">Ref: {m.linked_ref}</span>}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </main>
  );
}
