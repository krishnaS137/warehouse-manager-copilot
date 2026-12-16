import React, { useMemo, useState } from "react";
import { buildAuditTable } from "../utils/humanize.js";
import DataTable from "./DataTable.jsx";
import ViewModeToggle from "./ViewModeToggle.jsx";

/**
 * Append-only audit and correlation trace viewer translated into plain-English operational activity.
 */
export default function AuditView({ audit, entityNames = {}, showRawJson, onToggleRawJson }) {
  const [businessOnly, setBusinessOnly] = useState(false);

  const { columns, rows } = useMemo(
    () => buildAuditTable(audit, entityNames, businessOnly),
    [audit, entityNames, businessOnly]
  );

  return (
    <main id="main-workspace" className="panel-card">
      <div className="panel-toolbar">
        <div>
          <h1>
            Audit &amp; Correlation Trace <span className="count-pill mono">{audit.length}</span>
          </h1>
          <p className="muted">
            Activity timeline of manager approvals, warehouse updates, proposals, and Copilot checks.
          </p>
        </div>
        <div className="toolbar-controls">
          {!showRawJson && (
            <button
              type="button"
              className={`btn-secondary btn-sm ${businessOnly ? "btn-filter-active" : ""}`}
              onClick={() => setBusinessOnly((v) => !v)}
              aria-pressed={businessOnly}
            >
              {businessOnly ? "Showing Approvals & Saves" : "Approvals & Saves Only"}
            </button>
          )}
          <ViewModeToggle showRawJson={showRawJson} onToggle={onToggleRawJson} />
        </div>
      </div>

      {showRawJson ? (
        <pre className="json-view">{JSON.stringify(audit, null, 2)}</pre>
      ) : (
        <DataTable
          key={businessOnly ? "biz" : "all"}
          columns={columns}
          rows={rows}
          emptyMessage={
            businessOnly
              ? "No approvals or saved changes recorded yet."
              : "No audit events recorded yet."
          }
          filterPlaceholder="Filter activity by person, product, action, or event…"
        />
      )}
    </main>
  );
}
