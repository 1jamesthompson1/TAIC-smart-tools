/**
 * Admin detail view for one conversation, its traces, and cost.
 *
 * @module
 */
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, apiFetch, rawConversationUrl, redirectToLogin } from "../api";
import { ActivityStepCard } from "../components/ActivityStepCard";
import { Loading } from "../components/Spinner";
import { money, moneyNZD, number, text } from "../format";
import type {
  ActivityItem,
  ActivityStep,
  ConversationDetail,
  MessageItem,
} from "../types";

/** Render one conversation's transcript, traces, cost, and admin actions. */
export function ConversationDetailPage() {
  const { username = "", id = "" } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState<ConversationDetail | null>(null);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [confirmText, setConfirmText] = useState("");
  const [busy, setBusy] = useState(false);

  function load() {
    setError("");
    apiFetch<ConversationDetail>(
      `/conversations/${encodeURIComponent(username)}/${encodeURIComponent(id)}`,
    )
      .then(setData)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }

  useEffect(load, [username, id]);

  async function mutate(action: "delete" | "restore" | "purge", body: object = {}) {
    setBusy(true);
    setActionError("");
    try {
      const result = await apiFetch<{ ok: boolean; message?: string }>(
        `/conversations/${encodeURIComponent(username)}/${encodeURIComponent(id)}/${action}`,
        { method: "POST", body: JSON.stringify(body) },
      );
      if (!result.ok) {
        setActionError(result.message || "The action failed.");
        return;
      }
      if (action === "purge") navigate("/admin/conversations");
      else load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        redirectToLogin();
        return;
      }
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (error) {
    return (
      <section className="panel">
        <h1>Conversation unavailable</h1>
        <p>{error}</p>
        <Link className="button" to="/admin/conversations">Back to conversations</Link>
      </section>
    );
  }
  if (!data) return <Loading label="Loading conversation…" />;

  const conversation = data.conversation;
  const cost = data.cost;
  return (
    <>
      <p className="small"><Link to="/admin/conversations">← Back to conversations</Link></p>
      <div className="panel-head">
        <div>
          <h1>{conversation.conversation_title || "Untitled Conversation"}</h1>
          <p className="subtitle">
            {conversation.username} ·{" "}
            {conversation.deleted ? (
              <span className="badge deleted">deleted {conversation.deleted_at}</span>
            ) : (
              <span className="badge ok">active</span>
            )}
          </p>
        </div>
        <a className="button secondary" href={rawConversationUrl(username, id)}>
          Download JSON
        </a>
      </div>

      {conversation.last_run_status === "error" && (
        <div className="notice error-text" role="alert">
          <strong>Last assistant run failed</strong>
          {conversation.last_error_at && (
            <span className="muted small"> · {conversation.last_error_at}</span>
          )}
          {conversation.last_error && (
            <pre className="error-detail">{conversation.last_error}</pre>
          )}
        </div>
      )}

      <details className="meta-details" open={!conversation.deleted}>
        <summary>
          <span>User <strong>{conversation.username}</strong></span>
          <span>Updated <strong>{conversation.last_updated_nzt || conversation.last_updated}</strong></span>
          <span><strong>{number(conversation.message_count)}</strong> messages</span>
          {cost.available && <span>Trace API cost <strong>{moneyNZD(cost.total_cost_usd, data.nzd_per_usd)}</strong></span>}
          <span>v<strong>{text(conversation.app_version)}</strong></span>
          <span className="chev">›</span>
        </summary>
        <div className="meta-grid">
          <Meta label="Conversation ID" value={conversation.id} mono />
          <Meta label="User" value={conversation.username} />
          <Meta label="Environment" value={text(conversation.environment)} />
          <Meta label="Messages" value={`${conversation.message_count} (${data.raw_message_count} raw entries)`} />
          <Meta label="Created (NZT)" value={conversation.created_at_nzt || conversation.created_at} />
          <Meta label="Last updated (NZT)" value={conversation.last_updated_nzt || conversation.last_updated} />
          <Meta label="App / DB version" value={`${text(conversation.app_version)} / ${text(conversation.db_version)}`} />
          <Meta
            label="Token usage"
            value={cost.available ? `${number(cost.total_tokens)} tokens (${number(cost.input_tokens)} in / ${number(cost.output_tokens)} out)` : "Not recorded"}
          />
          <Meta label="Trace API cost" value={cost.available ? moneyNZD(cost.total_cost_usd, data.nzd_per_usd) : "Not available"} />
        </div>
      </details>

      <div className="actions">
        {conversation.deleted ? (
          <button type="button" disabled={busy} onClick={() => mutate("restore")}>
            Restore conversation
          </button>
        ) : (
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => {
              if (window.confirm("Soft-delete this conversation? The blob is kept and can be restored.")) {
                void mutate("delete");
              }
            }}
          >
            Soft delete
          </button>
        )}
        {actionError && <span className="error-text">{actionError}</span>}
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>Transcript</h2>
          <div className="transcript-tools">
            <span className="muted small">{data.transcript.length} display items</span>
            <button
              type="button"
              className="small secondary"
              onClick={() => {
                document.querySelectorAll<HTMLDetailsElement>(".activity-group, .tool-step").forEach((node) => {
                  node.open = true;
                });
              }}
            >
              Expand all
            </button>
            <button
              type="button"
              className="small secondary"
              onClick={() => {
                document.querySelectorAll<HTMLDetailsElement>(".activity-group, .tool-step").forEach((node) => {
                  node.open = false;
                });
              }}
            >
              Collapse all
            </button>
          </div>
        </div>
        {data.transcript.length ? (
          <div className="transcript">
            {data.transcript.map((item, index) =>
              item.kind === "activity" ? (
                <ActivityGroup item={item} key={`activity-${index}`} />
              ) : (
                <Message item={item} key={`message-${index}`} />
              ),
            )}
          </div>
        ) : (
          <div className="empty">This conversation has no display entries.</div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Token usage and cost</h2>
          <span className="muted small">{data.usage.turns} trace turns</span>
        </div>
        {cost.available ? (
          <>
            <div className="meta-grid">
              <Meta label="Total tokens" value={number(cost.total_tokens)} />
              <Meta label="Input / output" value={`${number(cost.input_tokens)} / ${number(cost.output_tokens)}`} />
              <Meta label="Cached input" value={number(cost.cached_input_tokens)} />
              <Meta label="Reasoning output" value={number(cost.reasoning_output_tokens)} />
              <Meta label="Cost (NZD)" value={moneyNZD(cost.total_cost_usd, data.nzd_per_usd)} />
              <Meta label="Pricing" value={`$${cost.input_cost_per_million}/M in · $${cost.output_cost_per_million}/M out`} />
            </div>
            <details className="cost-details">
              <summary>Pricing assumptions</summary>
              <p className="muted small">
                {cost.price_source} Verified {cost.price_verified}. USD cost: {money(cost.total_cost_usd)}; converted at NZ$
                {data.nzd_per_usd.toFixed(2)} per US$. Cached input: $
                {cost.cached_input_cost_per_million}/M; cache write: $
                {cost.cache_write_cost_per_million}/M.
                {cost.long_context && ` This conversation exceeded ${number(cost.long_context_threshold)} input tokens, so long-context multipliers were applied.`}
              </p>
              <p className="muted small">{cost.note}</p>
            </details>
          </>
        ) : (
          <div className="notice">
            {cost.reason} Usage is read from Application Insights traces, not from the conversation blob.
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Tracing</h2>
          <span className="muted small">{data.traces.length} traces found</span>
        </div>
        {data.trace_error && (
          <div className="notice">Could not query Application Insights: {data.trace_error}</div>
        )}
        {data.traces.length ? (
          <>
            <table>
              <thead>
                <tr>
                  <th>Time (NZT)</th>
                  <th>Trace ID</th>
                  <th>Span ID</th>
                  <th>Tokens</th>
                  <th>Cost</th>
                </tr>
              </thead>
              <tbody>
                {data.traces.map((trace) => (
                  <tr key={trace.trace_id}>
                    <td className="muted small nowrap">{trace.timestamp_nzt || trace.timestamp}</td>
                    <td className="mono">{trace.trace_id}</td>
                    <td className="mono">{trace.span_id}</td>
                    <td className="nowrap">{number(trace.total_tokens)}</td>
                    <td className="nowrap">{moneyNZD(trace.cost_usd, data.nzd_per_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="tool-label">Application Insights query for the first trace</div>
            <pre className="kql">{data.trace_query}</pre>
          </>
        ) : (
          <div className="notice">
            No traces were found for this conversation ID in Application Insights. The trace may be outside retention, or the app may not have exported it.
          </div>
        )}
        <div className="tool-label">Application Insights query for this conversation</div>
        <pre className="kql">{data.conversation_query}</pre>
      </section>

      <div className="danger-zone">
        <h2>Permanent deletion</h2>
        <p>This removes the conversation snapshot, any legacy transcript blob,
          and the metadata row. It cannot be undone. Type the conversation ID to
          confirm.</p>
        <input
          type="text"
          value={confirmText}
          placeholder={conversation.id}
          onChange={(event) => setConfirmText(event.target.value)}
          autoComplete="off"
        />
        <button
          type="button"
          className="danger"
          disabled={busy || confirmText.trim() !== conversation.id}
          onClick={() => {
            if (window.confirm("Permanently delete this conversation? This cannot be undone.")) {
              void mutate("purge", { confirm: confirmText.trim() });
            }
          }}
        >
          Permanently delete
        </button>
      </div>
    </>
  );
}

function Meta({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="meta-item">
      <div className="meta-label">{label}</div>
      <div className={`meta-value ${mono ? "mono" : ""}`}>{value}</div>
    </div>
  );
}

function Message({ item }: { item: MessageItem }) {
  return (
    <article className={`chat-message ${["user", "assistant", "system", "tool"].includes(item.role) ? item.role : ""}`}>
      <div className="chat-meta">
        <span className="role">{item.role || "unknown"}</span>
        {item.title && <span className="badge">{item.title}</span>}
      </div>
      <div className="chat-content">{item.content || "(no display content)"}</div>
      {item.suffix && <div className="chat-suffix">{item.suffix}</div>}
    </article>
  );
}

function ActivityGroup({ item }: { item: ActivityItem }) {
  return (
    <details className="activity-group" open={item.pending}>
      <summary>
        <span className="activity-icon">⚙️</span>
        <span>{item.count} {item.count === 1 ? "step" : "steps"}</span>
        <span className="activity-names">
          {item.names.join(" · ")}
          {item.extra_names > 0 ? ` +${item.extra_names}` : ""}
        </span>
        <span className="chev">›</span>
      </summary>
      <div className="activity-body">
        {item.steps.map((step, index) => (
          <ToolStep step={step} key={`${step.call_id || step.title}-${index}`} />
        ))}
      </div>
    </details>
  );
}

function ToolStep({ step }: { step: ActivityStep }) {
  return (
    <ActivityStepCard
      step={{
        kind: step.kind === "reasoning" ? "reasoning" : "tool",
        title: step.title,
        content: step.content,
        arguments: step.arguments,
        output: step.output,
        callId: step.call_id,
        running: step.status === "pending",
      }}
    />
  );
}
