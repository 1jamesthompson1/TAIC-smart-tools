/**
 * Admin knowledge-search log browser with filters and pagination.
 *
 * @module
 */
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { apiFetch } from "../api";
import { Loading } from "../components/Spinner";
import { number, text } from "../format";
import type { Paginated, SearchRow } from "../types";

/** Render the filterable, paginated admin search-log list. */
export function SearchesPage() {
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState<Paginated<SearchRow> | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [username, setUsername] = useState(params.get("username") ?? "");
  const query = params.toString();

  useEffect(() => {
    setError("");
    apiFetch<Paginated<SearchRow>>(`/searches?${query}`)
      .then(setData)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, [query]);

  return (
    <>
      <h1>Knowledge searches</h1>
      <p className="subtitle">
        {data ? `${number(data.total)} searches matching the current filters.` : "Loading…"}
      </p>
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const next = new URLSearchParams(params);
          if (q.trim()) next.set("q", q.trim());
          else next.delete("q");
          if (username.trim()) next.set("username", username.trim());
          else next.delete("username");
          next.delete("page");
          setParams(next);
        }}
      >
        <label className="field">
          <span>Search</span>
          <input type="search" value={q} placeholder="Query, search ID, or user" onChange={(event) => setQ(event.target.value)} />
        </label>
        <label className="field">
          <span>User</span>
          <input type="text" value={username} placeholder="Username or email" onChange={(event) => setUsername(event.target.value)} />
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={params.get("errors_only") === "true"}
            onChange={(event) => {
              const next = new URLSearchParams(params);
              if (event.target.checked) next.set("errors_only", "true");
              else next.delete("errors_only");
              next.delete("page");
              setParams(next);
            }}
          />
          Errors only
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={params.get("include_dev") === "true"}
            onChange={(event) => {
              const next = new URLSearchParams(params);
              if (event.target.checked) next.set("include_dev", "true");
              else next.delete("include_dev");
              next.delete("page");
              setParams(next);
            }}
          />
          Include dev account
        </label>
        <button type="submit">Filter</button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setQ("");
            setUsername("");
            setParams({});
          }}
        >
          Clear
        </button>
      </form>

      {error && <div className="notice error-text">{error}</div>}
      <section className="panel">
        {data?.rows.length ? (
          <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Query</th>
                <th>User</th>
                <th>Type</th>
                <th>Results</th>
                <th>Status</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={`${row.username}/${row.search_id}`}>
                  <td>
                    <div className="truncate" title={row.query}>{text(row.query || "(empty query)")}</div>
                    <div className="mono muted small">{row.search_id}</div>
                  </td>
                  <td>{row.username}</td>
                  <td>{row.search_type}</td>
                  <td>{number(row.relevant_results)} / {number(row.total_results)}</td>
                  <td>
                    {row.has_error ? (
                      <>
                        <span className="badge error">error</span>
                        <div className="small error-text">{row.error_message}</div>
                      </>
                    ) : (
                      <span className="badge ok">ok</span>
                    )}
                  </td>
                  <td className="muted small nowrap">{row.search_timestamp}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        ) : data ? (
          <div className="empty">No searches match these filters.</div>
        ) : (
          <Loading label="Loading searches…" />
        )}
        {data && data.pages > 1 && (
          <div className="pager">
            {data.page > 1 && (
              <>
                <PageButton page={1} setPage={(page) => setPage(params, setParams, page)} label="First" />
                <PageButton page={data.page - 1} setPage={(page) => setPage(params, setParams, page)} label="← Previous" />
              </>
            )}
            <span className="current">Page {data.page} of {data.pages}</span>
            {data.page < data.pages && (
              <>
                <PageButton page={data.page + 1} setPage={(page) => setPage(params, setParams, page)} label="Next →" />
                <PageButton page={data.pages} setPage={(page) => setPage(params, setParams, page)} label="Last" />
              </>
            )}
          </div>
        )}
      </section>
    </>
  );
}

function PageButton({ page, setPage, label }: { page: number; setPage: (page: number) => void; label: string }) {
  return (
    <button type="button" className="secondary small" onClick={() => setPage(page)}>
      {label}
    </button>
  );
}

function setPage(params: URLSearchParams, setParams: (next: URLSearchParams) => void, page: number) {
  const next = new URLSearchParams(params);
  next.set("page", String(page));
  setParams(next);
}
