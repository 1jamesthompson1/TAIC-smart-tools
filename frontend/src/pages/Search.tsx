/**
 * Knowledge-search page with filters, result table, and saved searches.
 *
 * @module
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Columns3,
  Download,
  Search,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { appFetch } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { SkeletonList, SkeletonRows, Spinner } from "../components/Spinner";
import { number, text } from "../format";
import type { SavedSearch, SearchResultRow, SearchResponse } from "../types";

const DOC_TYPES = ["Safety issues", "Safety recommendations", "Report sections", "Report summaries"];
const MODES = ["Aviation", "Rail", "Maritime"];
const AGENCIES = ["TAIC", "ATSB", "TSB"];
const DOC_REVERSE: Record<string, string> = {
  safety_issue: "Safety issues",
  recommendation: "Safety recommendations",
  section: "Report sections",
  summary: "Report summaries",
  report: "Report",
};
const MODE_REVERSE: Record<string, string> = {
  "0": "Aviation",
  "1": "Rail",
  "2": "Maritime",
};
const DOC_SHORT: Record<string, string> = {
  safety_issue: "Safety issue",
  recommendation: "Recommendation",
  section: "Section",
  summary: "Summary",
  report: "Report",
};

type ColumnKey =
  | "agency_id"
  | "report_id"
  | "year"
  | "mode"
  | "agency"
  | "document_type"
  | "matched"
  | "relevance"
  | "document"
  | "fatalities"
  | "injuries";

type ColumnDefinition = {
  key: ColumnKey;
  label: string;
  defaultVisible: boolean;
  numeric?: boolean;
  width?: string;
};

const COLUMNS: ColumnDefinition[] = [
  { key: "agency_id", label: "Agency ID", defaultVisible: false, width: "13%" },
  { key: "report_id", label: "Report ID", defaultVisible: true, width: "16%" },
  { key: "year", label: "Year", defaultVisible: false, numeric: true, width: "7%" },
  { key: "mode", label: "Mode", defaultVisible: false, width: "9%" },
  { key: "agency", label: "Agency", defaultVisible: false, width: "11%" },
  { key: "document_type", label: "Type", defaultVisible: true, width: "12%" },
  { key: "matched", label: "Matched", defaultVisible: true, width: "18%" },
  { key: "relevance", label: "Relevance", defaultVisible: false, numeric: true, width: "9%" },
  { key: "document", label: "Document", defaultVisible: true },
  { key: "fatalities", label: "Fatalities", defaultVisible: false, numeric: true, width: "7%" },
  { key: "injuries", label: "Injuries", defaultVisible: false, numeric: true, width: "7%" },
];

const DEFAULT_COLUMNS = COLUMNS.filter((column) => column.defaultVisible).map(
  (column) => column.key,
);

function sortValue(row: SearchResultRow, key: ColumnKey): string | number | null {
  const value = row[key];
  if (value === undefined || value === null || value === "") return null;
  if (key === "year" || key === "relevance" || key === "fatalities" || key === "injuries") {
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : null;
  }
  return String(value).toLowerCase();
}

/** Render the knowledge-search form, results table, and saved-search history. */
export function SearchPage() {
  const currentYear = new Date().getFullYear();
  const [query, setQuery] = useState("");
  const [yearStart, setYearStart] = useState(2007);
  const [yearEnd, setYearEnd] = useState(currentYear);
  const [docTypes, setDocTypes] = useState<string[]>(["Safety issues", "Safety recommendations"]);
  const [modes, setModes] = useState<string[]>(["Aviation", "Rail", "Maritime"]);
  const [agencies, setAgencies] = useState<string[]>(["TAIC"]);
  const [relevance, setRelevance] = useState(0.2);
  const [location, setLocation] = useState("");
  const [occurrenceType, setOccurrenceType] = useState("");
  const [fatalitiesMin, setFatalitiesMin] = useState("");
  const [fatalitiesMax, setFatalitiesMax] = useState("");
  const [occurrenceTypeOptions, setOccurrenceTypeOptions] = useState<string[]>([]);
  const [entireReports, setEntireReports] = useState(false);
  const [loading, setLoading] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [error, setError] = useState("");
  const [results, setResults] = useState<SearchResultRow[]>([]);
  const [message, setMessage] = useState("");
  const [searchId, setSearchId] = useState<string | null>(null);
  const [history, setHistory] = useState<SavedSearch[]>([]);
  const [filterText, setFilterText] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<SavedSearch | null>(null);
  const [visibleColumns, setVisibleColumns] = useState<ColumnKey[]>(DEFAULT_COLUMNS);
  const [columnsOpen, setColumnsOpen] = useState(false);
  const [sortKey, setSortKey] = useState<ColumnKey | null>(null);
  const [sortDirection, setSortDirection] = useState<"asc" | "desc">("asc");

  const loadHistory = useCallback(async () => {
    try {
      const response = await appFetch<{ rows: SavedSearch[] }>("/searches");
      setHistory(response.rows || []);
    } catch (caught) {
      console.error(caught);
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  useEffect(() => {
    appFetch<{ occurrence_types?: string[] }>("/search/options")
      .then((response) => setOccurrenceTypeOptions(response.occurrence_types || []))
      .catch((caught) => console.error(caught));
  }, []);

  async function runSearch() {
    setLoading(true);
    setError("");
    setResults([]);
    setMessage("");
    try {
      const occurrenceTypes = occurrenceType
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean);
      const response = await appFetch<SearchResponse>("/search", {
        method: "POST",
        body: JSON.stringify({
          query,
          year_start: yearStart,
          year_end: yearEnd,
          document_types: docTypes,
          modes,
          agencies,
          relevance,
          location: location.trim(),
          occurrence_types: occurrenceTypes,
          fatalities_min: fatalitiesMin.trim() === "" ? null : Number(fatalitiesMin),
          fatalities_max: fatalitiesMax.trim() === "" ? null : Number(fatalitiesMax),
          entire_reports: entireReports,
        }),
      });
      setResults(response.results || []);
      setMessage(response.message || "");
      setSearchId(response.search_id);
      await loadHistory();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }

  async function loadSearch(id: string) {
    setLoading(true);
    setError("");
    try {
      const response = await appFetch<{
        results: SearchResultRow[];
        message: string;
        settings: {
          query?: string;
          year_range?: [number, number];
          agencies?: string[];
          document_type?: string[];
          modes?: string[];
          location?: string | null;
          occurrence_type?: string[];
          fatalities_range?: [number, number] | null;
        };
      }>(`/searches/${encodeURIComponent(id)}`);
      const loadedResults = response.results || [];
      setResults(loadedResults);
      setEntireReports(loadedResults.some((row) => row.matched !== undefined));
      setMessage(response.message || "");
      setSearchId(id);
      const settings = response.settings || {};
      if (settings.query !== undefined) setQuery(settings.query);
      if (Array.isArray(settings.year_range)) {
        setYearStart(settings.year_range[0]);
        setYearEnd(settings.year_range[1]);
      }
      if (Array.isArray(settings.agencies)) setAgencies(settings.agencies);
      if (Array.isArray(settings.document_type)) {
        setDocTypes(settings.document_type.map((value) => DOC_REVERSE[value] || value));
      }
      if (Array.isArray(settings.modes)) {
        setModes(settings.modes.map((value) => MODE_REVERSE[value] || value));
      }
      setLocation(settings.location || "");
      setOccurrenceType(
        Array.isArray(settings.occurrence_type)
          ? settings.occurrence_type.join(", ")
          : "",
      );
      if (Array.isArray(settings.fatalities_range)) {
        setFatalitiesMin(String(settings.fatalities_range[0]));
        setFatalitiesMax(
          settings.fatalities_range[1] === -1
            ? ""
            : String(settings.fatalities_range[1]),
        );
      } else {
        setFatalitiesMin("");
        setFatalitiesMax("");
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    const target = deleteTarget;
    setDeleteTarget(null);
    try {
      await appFetch(`/searches/${encodeURIComponent(target.search_id)}/delete`, {
        method: "POST",
      });
      if (searchId === target.search_id) {
        setSearchId(null);
        setResults([]);
        setMessage("");
      }
      await loadHistory();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  function toggle(list: string[], value: string, setter: (next: string[]) => void) {
    setter(list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);
  }

  const filtered = useMemo(() => {
    const needle = filterText.trim().toLowerCase();
    if (!needle) return results;
    return results.filter((row) => JSON.stringify(row).toLowerCase().includes(needle));
  }, [filterText, results]);

  const sorted = useMemo(() => {
    if (!sortKey) return filtered;
    const rows = [...filtered];
    rows.sort((left, right) => {
      const a = sortValue(left, sortKey);
      const b = sortValue(right, sortKey);
      if (a === null && b === null) return 0;
      if (a === null) return 1;
      if (b === null) return -1;
      const comparison =
        typeof a === "number" && typeof b === "number"
          ? a - b
          : String(a).localeCompare(String(b), undefined, {
              numeric: true,
              sensitivity: "base",
            });
      return sortDirection === "asc" ? comparison : -comparison;
    });
    return rows;
  }, [filtered, sortDirection, sortKey]);

  const visibleColumnDefinitions = COLUMNS.filter(
    (column) =>
      visibleColumns.includes(column.key) &&
      (column.key !== "matched" || entireReports),
  );

  function toggleColumn(key: ColumnKey) {
    setVisibleColumns((current) => {
      if (current.includes(key)) {
        return current.length > 1 ? current.filter((value) => value !== key) : current;
      }
      return COLUMNS.filter(
        (column) => current.includes(column.key) || column.key === key,
      ).map((column) => column.key);
    });
  }

  function changeSort(key: ColumnKey) {
    if (sortKey === key) {
      setSortDirection((current) => (current === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDirection("asc");
  }

  const summary = useMemo(() => {
    const count = (key: string, label: (value: string) => string = (value) => value) => {
      const counts = new Map<string, number>();
      for (const row of results) {
        const value = String((row as Record<string, unknown>)[key] ?? "Unknown");
        const formatted = label(value);
        counts.set(formatted, (counts.get(formatted) || 0) + 1);
      }
      return [...counts.entries()].sort((a, b) => b[1] - a[1]);
    };
    return {
      docType: count("document_type", (value) => DOC_REVERSE[value] || value),
      mode: count("mode"),
      agency: count("agency"),
      year: count("year").sort((a, b) => a[0].localeCompare(b[0])),
    };
  }, [results]);

  function exportXlsx() {
    if (!searchId) return;
    window.location.href = `/api/searches/${encodeURIComponent(searchId)}/export`;
  }

  function renderCell(row: SearchResultRow, key: ColumnKey) {
    const value = row[key];
    if (key === "report_id" || key === "agency_id") {
      const label = text(String(value || ""));
      return row.url ? (
        <a
          href={String(row.url)}
          target="_blank"
          rel="noreferrer"
          title="Open report on agency website"
        >
          {label}
        </a>
      ) : (
        label
      );
    }
    if (key === "document_type") {
      const raw = String(value ?? "");
      return text(DOC_SHORT[raw] || raw);
    }
    if (key === "relevance") {
      return value === undefined || value === null
        ? "—"
        : `${Math.round(Number(value) * 100)}%`;
    }
    if (key === "document") {
      const document = String(value || "");
      return (
        <div className="doc-snippet" title={document}>
          {document ? document.slice(0, 320) : "—"}
        </div>
      );
    }
    return text(value === undefined ? undefined : String(value));
  }

  return (
    <div className="search-layout">
      <aside className="search-sidebar" aria-label="Previous searches">
        <div className="sidebar-head">
          <h2>Previous searches</h2>
        </div>
        {historyLoading ? (
          <SkeletonList rows={5} />
        ) : (
          <div className="conversation-list">
            {history.map((search) => (
              <div
                key={search.search_id}
                className={`conversation-item ${search.search_id === searchId ? "active" : ""}`}
              >
                <button
                  type="button"
                  className="conversation-load"
                  onClick={() => loadSearch(search.search_id)}
                >
                  <div className="conversation-title">{search.query || "(empty query)"}</div>
                  <div className="muted small">
                    {search.search_timestamp} · {number(search.relevant_results)} results
                  </div>
                </button>
                <button
                  type="button"
                  className="danger small icon-btn"
                  title="Delete search"
                  aria-label="Delete search"
                  onClick={() => setDeleteTarget(search)}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
            {!history.length && <div className="muted small">No searches yet.</div>}
          </div>
        )}
      </aside>

      <section className="search-main">
        <h1>Knowledge Search</h1>
        {error && (
          <div className="notice error-text" role="alert">
            {error}
          </div>
        )}

        <form
          className="search-form"
          onSubmit={(event) => {
            event.preventDefault();
            runSearch();
          }}
        >
          <div className="search-row">
            <div className="search-input-wrap">
              <Search size={16} className="search-icon" aria-hidden="true" />
              <input
                type="text"
                className="search-query"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search query (wrap in quotes for exact FTS)…"
              />
            </div>
            <button type="submit" disabled={loading}>
              {loading ? <Spinner size={14} /> : <Search size={14} />}
              {loading ? "Searching…" : "Search"}
            </button>
            <label
              className="check search-option"
              title="Group matching snippets into one row per report. A report matches if any of its snippets matches."
            >
              <input
                type="checkbox"
                checked={entireReports}
                onChange={(event) => setEntireReports(event.target.checked)}
              />
              Entire reports
            </label>
            {searchId && (
              <button type="button" className="secondary" onClick={exportXlsx}>
                <Download size={14} /> Download XLSX
              </button>
            )}
          </div>

          <details className="filters-panel" open>
            <summary>
              <SlidersHorizontal size={14} /> Filters
            </summary>
            <div className="filters-grid">
              <label className="field">
                <span>Year from</span>
                <input
                  type="number"
                  min={2000}
                  max={currentYear}
                  value={yearStart}
                  onChange={(event) => setYearStart(Number(event.target.value))}
                />
              </label>
              <label className="field">
                <span>Year to</span>
                <input
                  type="number"
                  min={2000}
                  max={currentYear}
                  value={yearEnd}
                  onChange={(event) => setYearEnd(Number(event.target.value))}
                />
              </label>
              <label className="field">
                <span>Relevance</span>
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.01}
                  value={relevance}
                  onChange={(event) => setRelevance(Number(event.target.value))}
                />
              </label>
              <label className="field">
                <span>Location</span>
                <input
                  type="text"
                  value={location}
                  onChange={(event) => setLocation(event.target.value)}
                  placeholder="e.g. Wellington or New Zealand"
                />
              </label>
              <label className="field">
                <span>Occurrence type</span>
                <input
                  type="text"
                  list="occurrence-type-options"
                  value={occurrenceType}
                  onChange={(event) => setOccurrenceType(event.target.value)}
                  placeholder="e.g. Derailment"
                  title="Pick an occurrence type or enter comma-separated values"
                />
                <datalist id="occurrence-type-options">
                  {occurrenceTypeOptions.map((value) => (
                    <option key={value} value={value} />
                  ))}
                </datalist>
              </label>
              <label className="field">
                <span>Fatalities min</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={fatalitiesMin}
                  onChange={(event) => setFatalitiesMin(event.target.value)}
                  placeholder="Any"
                />
              </label>
              <label className="field">
                <span>Fatalities max</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={fatalitiesMax}
                  onChange={(event) => setFatalitiesMax(event.target.value)}
                  placeholder="Any"
                />
              </label>
              <fieldset className="field">
                <legend>Document types</legend>
                {DOC_TYPES.map((value) => (
                  <label key={value} className="check">
                    <input
                      type="checkbox"
                      checked={docTypes.includes(value)}
                      onChange={() => toggle(docTypes, value, setDocTypes)}
                    />
                    {value}
                  </label>
                ))}
              </fieldset>
              <fieldset className="field">
                <legend>Modes</legend>
                {MODES.map((value) => (
                  <label key={value} className="check">
                    <input
                      type="checkbox"
                      checked={modes.includes(value)}
                      onChange={() => toggle(modes, value, setModes)}
                    />
                    {value}
                  </label>
                ))}
              </fieldset>
              <fieldset className="field">
                <legend>Agencies</legend>
                {AGENCIES.map((value) => (
                  <label key={value} className="check">
                    <input
                      type="checkbox"
                      checked={agencies.includes(value)}
                      onChange={() => toggle(agencies, value, setAgencies)}
                    />
                    {value}
                  </label>
                ))}
              </fieldset>
            </div>
          </details>
        </form>

        {message && <div className="search-message">{message}</div>}

        {loading && (
          <div className="panel">
            <SkeletonRows rows={7} columns={7} />
          </div>
        )}

        {!loading && results.length > 0 && (
          <>
            <div className="summary-cards">
              <SummaryCard title="Document type" entries={summary.docType} />
              <SummaryCard title="Mode" entries={summary.mode} />
              <SummaryCard title="Agency" entries={summary.agency} />
              <SummaryCard title="Year" entries={summary.year} />
            </div>
            <div className="results-head">
              <input
                className="filter-results"
                value={filterText}
                onChange={(event) => setFilterText(event.target.value)}
                placeholder="Filter results…"
                aria-label="Filter results"
              />
              <div className="results-actions">
                <span className="muted small">{number(sorted.length)} shown</span>
                <div className="columns-control">
                  <button
                    type="button"
                    className="secondary small"
                    aria-expanded={columnsOpen}
                    onClick={() => setColumnsOpen((current) => !current)}
                  >
                    <Columns3 size={14} /> Columns
                  </button>
                  {columnsOpen && (
                    <div className="columns-menu" role="group" aria-label="Visible columns">
                      <div className="columns-menu-head">
                        <strong>Columns</strong>
                        <button
                          type="button"
                          className="secondary small"
                          onClick={() => setVisibleColumns(DEFAULT_COLUMNS)}
                        >
                          Reset
                        </button>
                      </div>
                      {COLUMNS.filter(
                        (column) => column.key !== "matched" || entireReports,
                      ).map((column) => (
                        <label key={column.key} className="check">
                          <input
                            type="checkbox"
                            checked={visibleColumns.includes(column.key)}
                            onChange={() => toggleColumn(column.key)}
                          />
                          {column.label}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
            <div className="results-table-wrap">
              <table className="results-table">
                <colgroup>
                  {visibleColumnDefinitions.map((column) => (
                    <col key={column.key} style={column.width ? { width: column.width } : undefined} />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    {visibleColumnDefinitions.map((column) => (
                      <th
                        key={column.key}
                        className={column.numeric ? "numeric" : undefined}
                        aria-sort={
                          sortKey === column.key
                            ? sortDirection === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <button
                          type="button"
                          className="sort-header"
                          onClick={() => changeSort(column.key)}
                        >
                          {column.label}
                          {sortKey === column.key ? (
                            sortDirection === "asc" ? (
                              <ArrowUp size={12} aria-hidden="true" />
                            ) : (
                              <ArrowDown size={12} aria-hidden="true" />
                            )
                          ) : (
                            <ArrowUpDown
                              size={12}
                              className="sort-idle"
                              aria-hidden="true"
                            />
                          )}
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {sorted.map((row, index) => (
                    <tr key={`${String(row.agency_id || row.report_id || "result")}-${index}`}>
                      {visibleColumnDefinitions.map((column) => (
                        <td key={column.key} className={column.numeric ? "numeric" : undefined}>
                          {renderCell(row, column.key)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {!loading && !results.length && message && (
          <div className="empty">No results to display.</div>
        )}
      </section>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete search?"
        message={`"${deleteTarget?.query || "(empty query)"}" will be removed from your search history.`}
        confirmLabel="Delete"
        danger
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}

function SummaryCard({ title, entries }: { title: string; entries: [string, number][] }) {
  const max = Math.max(1, ...entries.map((entry) => entry[1]));
  return (
    <div className="summary-card">
      <h3>{title}</h3>
      {entries.slice(0, 8).map(([label, value]) => (
        <div key={label} className="summary-row">
          <span className="summary-label" title={label}>
            {label}
          </span>
          <div className="summary-bar-wrap">
            <div className="summary-bar" style={{ width: `${(value / max) * 100}%` }} />
          </div>
          <span className="summary-val">{value}</span>
        </div>
      ))}
    </div>
  );
}
