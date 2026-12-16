import React, { useMemo, useState } from "react";
import { Inbox, Search, X } from "lucide-react";
import StatusPill from "./StatusPill.jsx";

const STATUS_COLUMNS = new Set(["status", "priority", "severity", "stock_status", "outcome", "result"]);

function formatCellValue(val) {
  if (val === null || val === undefined || val === "") return "—";
  if (typeof val === "object") return JSON.stringify(val);
  return String(val);
}

/**
 * Responsive, sticky-header data table supporting custom human column specs,
 * client-side filtering across both displayed text and underlying IDs, and resilient cell wrapping.
 */
export default function DataTable({
  rows,
  columns = null,
  emptyMessage = "No records found for this selection.",
  filterPlaceholder = "Filter by name, status, product, or ID…",
}) {
  const [query, setQuery] = useState("");

  const resolvedCols = useMemo(() => {
    if (columns && columns.length > 0) return columns;
    if (!rows || rows.length === 0) return [];
    return Object.keys(rows[0])
      .filter((c) => c !== "lines" && c !== "detail_json" && !c.startsWith("_"))
      .map((c) => ({
        key: c,
        label: c.replace(/_/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
        isStatus: STATUS_COLUMNS.has(c),
        mono: c.endsWith("_id"),
        numeric: typeof rows[0][c] === "number",
      }));
  }, [columns, rows]);

  const filteredRows = useMemo(() => {
    if (!rows || rows.length === 0) return [];
    const q = query.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((row) => {
      if (row._searchText && row._searchText.includes(q)) return true;
      return resolvedCols.some((col) => formatCellValue(row[col.key]).toLowerCase().includes(q));
    });
  }, [rows, resolvedCols, query]);

  if (!rows || rows.length === 0) {
    return (
      <div className="empty-box">
        <Inbox size={20} strokeWidth={1.75} aria-hidden="true" className="empty-box-icon" />
        <p>{emptyMessage}</p>
      </div>
    );
  }

  return (
    <div className="table-section">
      <div className="table-filter-bar">
        <div className="search-input-wrap">
          <Search size={15} strokeWidth={2} aria-hidden="true" className="search-icon" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={filterPlaceholder}
            aria-label="Filter table rows"
            spellCheck={false}
            autoComplete="off"
          />
          {query && (
            <button
              type="button"
              className="search-clear"
              onClick={() => setQuery("")}
              aria-label="Clear filter"
            >
              <X size={14} aria-hidden="true" />
            </button>
          )}
        </div>
        <span className="table-count mono" aria-live="polite">
          {query.trim()
            ? `${filteredRows.length} of ${rows.length} rows`
            : `${rows.length} ${rows.length === 1 ? "row" : "rows"}`}
        </span>
      </div>

      {filteredRows.length === 0 ? (
        <div className="empty-box">
          <p>No rows match “{query.trim()}”.</p>
          <button type="button" className="btn-secondary btn-sm" onClick={() => setQuery("")}>
            Clear filter
          </button>
        </div>
      ) : (
        <div className="table-wrap" role="region" aria-label="Data table" tabIndex={0}>
          <table className="data-table">
            <thead>
              <tr>
                {resolvedCols.map((col) => (
                  <th key={col.key} scope="col">
                    {col.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filteredRows.map((r, idx) => (
                <tr key={r._rowKey || r.id || r.task_id || r.audit_id || idx}>
                  {resolvedCols.map((col) => {
                    const val = r[col.key];
                    const display = formatCellValue(val);
                    const cellClasses = [
                      col.mono ? "mono" : "",
                      col.numeric ? "num-cell" : "",
                    ]
                      .filter(Boolean)
                      .join(" ");

                    return (
                      <td key={col.key} className={cellClasses}>
                        {col.isStatus ? (
                          <StatusPill value={display} />
                        ) : typeof val === "object" && val !== null ? (
                          <code className="table-json-chip" title={display}>
                            {display}
                          </code>
                        ) : (
                          display
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
