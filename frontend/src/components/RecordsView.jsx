import React, { useMemo } from "react";
import { RECORD_KINDS } from "../constants/warehouse.js";
import { buildRecordsTable } from "../utils/humanize.js";
import DataTable from "./DataTable.jsx";
import ViewModeToggle from "./ViewModeToggle.jsx";

/**
 * Live persisted SQLite records browser across all 16 warehouse tables and views,
 * formatted with resolved names, readable dates, and searchable reference codes.
 */
export default function RecordsView({
  recordKind,
  records,
  showRawJson,
  onSelectKind,
  onToggleRawJson,
}) {
  const { columns, rows } = useMemo(
    () => buildRecordsTable(recordKind, records),
    [recordKind, records]
  );

  return (
    <main id="main-workspace" className="panel-card">
      <div className="panel-toolbar">
        <div>
          <h1>
            Warehouse Records <span className="count-pill mono">{records.length}</span>
          </h1>
          <p className="muted">
            Live persisted warehouse state across inventory, orders, deliveries, tasks, and staff.
          </p>
        </div>
        <div className="toolbar-controls">
          <label htmlFor="record-kind-select" className="sr-only">
            Select warehouse record type
          </label>
          <select
            id="record-kind-select"
            value={recordKind}
            onChange={(e) => onSelectKind(e.target.value)}
          >
            {RECORD_KINDS.map((k) => (
              <option key={k.id} value={k.id}>
                {k.label}
              </option>
            ))}
          </select>
          <ViewModeToggle showRawJson={showRawJson} onToggle={onToggleRawJson} />
        </div>
      </div>

      {showRawJson ? (
        <pre className="json-view">{JSON.stringify(records, null, 2)}</pre>
      ) : (
        <DataTable key={recordKind} columns={columns} rows={rows} />
      )}
    </main>
  );
}
