import React from "react";
import { AlertTriangle, Check, Edit3, ShieldAlert, X } from "lucide-react";
import {
  ACTION_TITLES,
  cleanLegacyEmbeddedData,
  humanizePreviewFields,
  parsePreviewSummary,
} from "../utils/humanize.js";
import StatusPill from "./StatusPill.jsx";

/**
 * Human-in-the-loop approval gate formatted for clear operational review:
 * structured action steps, human names/dates, and explicit approval controls.
 */
export default function ActionPreviewGate({
  preview,
  editMode,
  editPrompt,
  busy,
  onApprove,
  onReject,
  onStartEdit,
  onCancelEdit,
  onChangeEditPrompt,
  onSaveEdit,
}) {
  if (!preview) return null;

  const actionTitle = ACTION_TITLES[preview.action_code] || "Action Preview";
  const { headline, steps } = parsePreviewSummary(preview.summary);
  const fields = humanizePreviewFields(preview);

  return (
    <section className="approval-dock" aria-label="Pending Action Preview">
      <div className="approval-head">
        <div className="approval-title-group">
          <span className="approval-icon-badge" aria-hidden="true">
            <ShieldAlert size={16} strokeWidth={2.1} />
          </span>
          <div className="approval-title-row">
            <strong>Action Preview Gate</strong>
            <span className="action-type-tag">{actionTitle}</span>
            {preview.payload?.task_id && (
              <span className="task-id-tag mono">Task {preview.payload.task_id}</span>
            )}
          </div>
        </div>
        <StatusPill value={preview.status} />
      </div>

      <div className="approval-body">
        {headline && <p className="approval-summary">{headline}</p>}

        {steps.length > 0 && (
          <ol className="preview-steps">
            {steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        )}

        {preview.warnings?.length > 0 && (
          <div className="warn-box" role="alert">
            <AlertTriangle size={16} strokeWidth={2} aria-hidden="true" className="warn-box-icon" />
            <div className="warn-box-lines">
              {preview.warnings.map((w, i) => (
                <div key={i}>Warning: {cleanLegacyEmbeddedData(w)}</div>
              ))}
            </div>
          </div>
        )}

        {preview.effects?.length > 0 && (
          <ul className="effects-list">
            {preview.effects.map((ef, i) => (
              <li key={i}>{cleanLegacyEmbeddedData(ef)}</li>
            ))}
          </ul>
        )}

        {!editMode ? (
          <>
            {fields.length > 0 && (
              <dl className="kv-grid">
                {fields.map((item, idx) => (
                  <div key={`${item.label}-${idx}`} className="kv-item">
                    <dt className="kv-key">{item.label}</dt>
                    <dd className="kv-val">{item.value}</dd>
                  </div>
                ))}
              </dl>
            )}
            <div className="approval-actions">
              <button
                type="button"
                className="btn-approve"
                onClick={onApprove}
                disabled={busy}
              >
                <Check size={16} strokeWidth={2.2} aria-hidden="true" />
                <span>Approve &amp; Execute</span>
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={onStartEdit}
                disabled={busy}
              >
                <Edit3 size={15} strokeWidth={2} aria-hidden="true" />
                <span>Edit Proposal</span>
              </button>
              <button
                type="button"
                className="btn-reject"
                onClick={onReject}
                disabled={busy}
              >
                <X size={16} strokeWidth={2.2} aria-hidden="true" />
                <span>Reject</span>
              </button>
            </div>
          </>
        ) : (
          <div className="edit-panel">
            <label htmlFor="preview-edit-prompt" className="edit-head">
              Tell the Copilot What to Change (or Ask for Options)
            </label>
            <textarea
              id="preview-edit-prompt"
              rows={3}
              className="edit-textarea"
              value={editPrompt}
              onChange={(e) => onChangeEditPrompt(e.target.value)}
              placeholder="e.g., “Who else is free and eligible for this task?” or “Assign it to Meera instead”…"
              disabled={busy}
              autoComplete="off"
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  onSaveEdit();
                }
              }}
            />
            <div className="approval-actions">
              <button
                type="button"
                className="btn-primary"
                onClick={onSaveEdit}
                disabled={busy || !editPrompt.trim()}
              >
                {busy ? "Thinking…" : "Apply or Ask"}
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={onCancelEdit}
                disabled={busy}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
