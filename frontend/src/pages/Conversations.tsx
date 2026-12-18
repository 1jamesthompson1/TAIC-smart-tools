/**
 * Admin conversation browser with filters and pagination.
 *
 * @module
 */
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiFetch } from "../api";
import { Loading } from "../components/Spinner";
import { moneyNZD, number, text } from "../format";
import type { ConversationRow, Paginated } from "../types";

/** Render the filterable, paginated admin conversation list. */
export function ConversationsPage() {
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState<Paginated<ConversationRow> | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [username, setUsername] = useState(params.get("username") ?? "");

  const query = params.toString();

  useEffect(() => {
    setError("");
    apiFetch<Paginated<ConversationRow>>(`/conversations?${query}`)
      .then(setData)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, [query]);

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = new URLSearchParams(params);
    if (q.trim()) next.set("q", q.trim());
    else next.delete("q");
    if (username.trim()) next.set("username", username.trim());
    else next.delete("username");
    next.delete("page");
    setParams(next);
  }

  function clearFilters() {
    setQ("");
    setUsername("");
    setParams({});
  }

  function setPage(page: number) {
    const next = new URLSearchParams(params);
    next.set("page", String(page));
    setParams(next);
  }

  return (
    <>
      <h1>Conversations</h1>
      <p className="subtitle">
        {data ? `${number(data.total)} conversations matching the current filters.` : "Loading…"}
      </p>
      <form className="filters" onSubmit={applyFilters}>
        <label className="field">
          <span>Search</span>
          <input
            type="search"
            value={q}
            placeholder="Title, conversation ID, or user"
            onChange={(event) => setQ(event.target.value)}
          />
        </label>
        <label className="field">
          <span>User</span>
          <input
            type="text"
            value={username}
            placeholder="Username or email"
            onChange={(event) => setUsername(event.target.value)}
          />
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={params.get("include_deleted") === "true"}
            onChange={(event) => {
              const next = new URLSearchParams(params);
              if (event.target.checked) next.set("include_deleted", "true");
              else next.delete("include_deleted");
              next.delete("page");
              setParams(next);
            }}
          />
          Include deleted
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
        <button type="button" className="secondary" onClick={clearFilters}>
          Clear
        </button>
      </form>

      {error && <div className="notice error-text">{error}</div>}
      {data?.trace_error && (
        <div className="notice">Trace cost is unavailable: {data.trace_error}</div>
      )}

      <section className="panel">
        {data?.rows.length ? (
          <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Conversation</th>
                <th>User</th>
                <th>Environment</th>
                <th>Version</th>
                <th>Messages</th>
                <th>Tokens</th>
                <th>Trace cost</th>
                <th>Created</th>
                <th>Updated</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={`${row.username}/${row.id}`}>
                  <td>
                    <Link to={`/admin/conversations/${encodeURIComponent(row.username)}/${encodeURIComponent(row.id)}`}>
                      {text(row.conversation_title || "Untitled Conversation")}
                    </Link>
                    <div className="mono muted small">{row.id}</div>
                  </td>
                  <td>{row.username}</td>
                  <td>{text(row.environment)}</td>
                  <td>
                    {row.app_version_url && row.app_version ? (
                      <a
                        href={row.app_version_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {row.app_version}
                      </a>
                    ) : (
                      text(row.app_version)
                    )}
                  </td>
                  <td>{number(row.message_count)}</td>
                  <td>{number(row.trace_tokens ?? 0)}</td>
                  <td>{moneyNZD(row.trace_cost, data?.nzd_per_usd)}</td>
                  <td className="muted small nowrap">{row.created_at}</td>
                  <td className="muted small nowrap">{row.last_updated}</td>
                  <td>
                    {row.deleted ? (
                      <span className="badge deleted">deleted</span>
                    ) : row.last_run_status === "error" ? (
                      <span
                        className="badge error"
                        title={row.last_error || "The last assistant run failed"}
                      >
                        error
                      </span>
                    ) : (
                      <span className="badge ok">active</span>
                    )}
                  </td>
                  <td>
                    <Link to={`/admin/conversations/${encodeURIComponent(row.username)}/${encodeURIComponent(row.id)}`}>
                      View →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        ) : data ? (
          <div className="empty">No conversations match these filters.</div>
        ) : (
          <Loading label="Loading conversations…" />
        )}
        {data && data.pages > 1 && (
          <div className="pager">
            {data.page > 1 && (
              <>
                <button type="button" className="secondary small" onClick={() => setPage(1)}>
                  First
                </button>
                <button type="button" className="secondary small" onClick={() => setPage(data.page - 1)}>
                  ← Previous
                </button>
              </>
            )}
            <span className="current">
              Page {data.page} of {data.pages}
            </span>
            {data.page < data.pages && (
              <>
                <button type="button" className="secondary small" onClick={() => setPage(data.page + 1)}>
                  Next →
                </button>
                <button type="button" className="secondary small" onClick={() => setPage(data.pages)}>
                  Last
                </button>
              </>
            )}
          </div>
        )}
      </section>
    </>
  );
}
