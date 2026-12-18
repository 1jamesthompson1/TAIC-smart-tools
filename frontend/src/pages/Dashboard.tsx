/**
 * Admin overview dashboard for usage, cost, and recent conversations.
 *
 * @module
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "../api";
import { Loading } from "../components/Spinner";
import { decimal, money, moneyNZD, number, text } from "../format";
import type { ConversationRow, DashboardStats, SearchRow } from "../types";

interface VersionUsage {
  version: string;
  conversations: number;
}

interface Overview {
  stats: DashboardStats;
  recent_conversations: ConversationRow[];
  recent_searches: SearchRow[];
  versions: VersionUsage[];
  selected_version: string;
  trace_error: string;
  nzd_per_usd: number;
}

/** Render the admin usage overview and recent conversations. */
export function DashboardPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [selectedVersion, setSelectedVersion] = useState("");
  const [includeDev, setIncludeDev] = useState(false);

  useEffect(() => {
    setError("");
    const params = new URLSearchParams();
    if (selectedVersion) params.set("app_version", selectedVersion);
    if (includeDev) params.set("include_dev", "true");
    apiFetch<Overview>(`/overview?${params.toString()}`)
      .then(setData)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, [includeDev, selectedVersion]);

  if (error) return <div className="notice error-text">{error}</div>;
  if (!data) return <Loading label="Loading overview…" />;

  const stats = data.stats;
  return (
    <>
      <h1>Usage overview</h1>
      <div className="dashboard-subtitle">
        <p className="subtitle">
          Live totals from conversation, search, and trace data.
        </p>
        <div className="dashboard-filters">
          <label className="field">
            <span>App version</span>
            <select
              value={selectedVersion}
              onChange={(event) => setSelectedVersion(event.target.value)}
            >
              <option value="">All versions</option>
              {(data?.versions ?? []).map((version) => (
                <option value={version.version} key={version.version}>
                  {version.version} ({version.conversations})
                </option>
              ))}
            </select>
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={includeDev}
              onChange={(event) => setIncludeDev(event.target.checked)}
            />
            Include dev account
          </label>
        </div>
      </div>
      {data.trace_error && (
        <div className="notice">Trace cost is unavailable: {data.trace_error}</div>
      )}
      <div className="stats">
        <Stat
          label="Conversations · 30 days"
          value={number(stats.conversations_30d)}
          hint={`7 days: ${number(stats.conversations_7d)} · ${number(stats.conversations_active)} active total`}
        />
        <Stat
          label="Usage API cost · 30 days"
          value={moneyNZD(stats.cost_30d, data.nzd_per_usd)}
          hint={`7 days: ${moneyNZD(stats.cost_7d, data.nzd_per_usd)} · ${number(stats.tokens_30d)} tokens`}
        />
        <Stat
          label="Avg conversation cost · 30 days"
          value={moneyNZD(stats.avg_cost_30d, data.nzd_per_usd)}
          hint={`Across ${number(stats.conversations_with_usage)} conversations with traces`}
        />
        <Stat
          label="Avg user messages · 30 days"
          value={`${decimal(stats.avg_user_messages_30d)} msgs`}
          hint={`7 days: ${decimal(stats.avg_user_messages_7d)} msgs`}
        />
        <Stat
          label="Unique users · 30 days"
          value={number(stats.users_30d)}
          hint={`7 days: ${number(stats.users_7d)} · ${number(stats.users_total)} total`}
        />
        <Stat
          label="Knowledge searches"
          value={number(stats.searches_total)}
          hint={`${number(stats.searches_7d)} in 7 days · ${number(stats.search_errors)} with errors`}
        />
        <Stat
          label="Assistant runs in error"
          value={number(stats.conversation_errors)}
          hint="Conversations whose last assistant run failed"
        />
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>Recent conversations</h2>
          <Link to="/admin/conversations">View all →</Link>
        </div>
        {data.recent_conversations.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th>User</th>
                  <th>Environment</th>
                  <th>Version</th>
                  <th>Messages</th>
                  <th>Trace cost</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_conversations.map((row) => (
                  <tr key={`${row.username}/${row.id}`}>
                    <td>
                      <Link to={`/admin/conversations/${encodeURIComponent(row.username)}/${encodeURIComponent(row.id)}`}>
                        {text(row.conversation_title || "Untitled")}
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
                    <td>{moneyNZD(row.trace_cost, data.nzd_per_usd)}</td>
                    <td className="muted small nowrap">{row.last_updated}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty">No conversations yet.</div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Recent searches</h2>
          <Link to="/admin/searches">View all →</Link>
        </div>
        {data.recent_searches.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Query</th>
                  <th>User</th>
                  <th>Type</th>
                  <th>Results</th>
                  <th>Version</th>
                  <th>Status</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_searches.map((row) => (
                  <tr key={`${row.username}/${row.search_id}`}>
                    <td>
                      <div className="truncate" title={row.query}>
                        {text(row.query || "(empty query)")}
                      </div>
                      <div className="mono muted small">{row.search_id}</div>
                    </td>
                    <td>{row.username}</td>
                    <td>{row.search_type}</td>
                    <td>{number(row.relevant_results)} / {number(row.total_results)}</td>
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
                    <td>
                      {row.has_error ? (
                        <span className="badge error">error</span>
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
        ) : (
          <div className="empty">No searches yet.</div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Most active users</h2>
          <span className="muted small">By active conversation count</span>
        </div>
        {stats.top_users.length ? (
          <table>
            <thead>
              <tr>
                <th>User</th>
                <th>Conversations</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {stats.top_users.map(([username, count]) => (
                <tr key={username}>
                  <td>{username}</td>
                  <td>{count}</td>
                  <td>
                    <Link to={`/admin/conversations?username=${encodeURIComponent(username)}`}>
                      View conversations →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="empty">No active users yet.</div>
        )}
      </section>
    </>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      <div className="stat-hint">{hint}</div>
    </div>
  );
}
