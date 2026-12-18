/**
 * Assistant chat page: conversation sidebar, AG-UI runtime, and PDF export.
 *
 * @module
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Download, Plus, Search, Share2, Trash2 } from "lucide-react";
import {
  AssistantRuntimeProvider,
  ExportedMessageRepository,
  useAui,
  useAuiState,
} from "@assistant-ui/react";
import { useAgUiRuntime } from "@assistant-ui/react-ag-ui";
import { HttpAgent } from "@ag-ui/client";
import { appFetch, getCsrfToken } from "../api";
import { fuzzyMatch } from "../fuzzy";
import { AssistantThread } from "../components/AssistantThread";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Loading, SkeletonList } from "../components/Spinner";
import type { ChatConversationMeta, TranscriptItem } from "../types";

const WELCOME_SUGGESTIONS = [
  {
    prompt:
      "How many safety issues since 2015 mention 'supervision'? Count distinct safety issues and break down by agency and mode.",
  },
  {
    prompt:
      "Search TAIC aviation investigations for fume or odour events involving engine oil, APU oil or hydraulic fluid. List the investigations and quote how each event was described.",
  },
  {
    prompt:
      "Compare the safety issues TAIC and ATSB identified in aviation between 2020-2025. What are the top 3 differences in focus areas?",
  },
];

function parseArguments(value: string): unknown {
  if (!value) return {};
  try {
    return JSON.parse(value);
  } catch {
    return {};
  }
}

function transcriptToAgui(transcript: TranscriptItem[]): any[] {
  const messages: any[] = [];
  let assistant: { id: string; role: "assistant"; content: any[] } | null = null;

  function flushAssistant() {
    if (assistant?.content.length) messages.push(assistant);
    assistant = null;
  }

  for (const item of transcript) {
    if (item.kind === "activity") {
      assistant ??= { id: crypto.randomUUID(), role: "assistant", content: [] };
      for (const step of item.steps) {
        if (step.kind === "reasoning") {
          if (step.content) {
            assistant.content.push({ type: "reasoning", text: step.content });
          }
          continue;
        }
        assistant.content.push({
          type: "tool-call",
          toolCallId: step.call_id || crypto.randomUUID(),
          toolName: step.name || step.title || "tool",
          args: parseArguments(step.arguments),
          argsText: step.arguments || "",
          ...(step.output ? { result: step.output } : {}),
        });
      }
      continue;
    }
    if (item.kind !== "message" || !item.content) continue;
    if (item.role === "user") {
      flushAssistant();
      messages.push({
        id: crypto.randomUUID(),
        role: "user",
        content: item.content,
      });
      continue;
    }
    if (item.role === "assistant") {
      assistant ??= { id: crypto.randomUUID(), role: "assistant", content: [] };
      assistant.content.push({ type: "text", text: item.content });
    }
  }
  flushAssistant();
  return messages;
}

function InitialMessages({ messages }: { messages: any[] }) {
  const aui = useAui();
  useEffect(() => {
    if (!messages.length) return;
    aui.thread.import(
      ExportedMessageRepository.fromBranchableArray(
        messages.map((message, index) => ({
          message,
          parentId: index > 0 ? messages[index - 1].id : null,
        })),
      ),
    );
  }, [aui, messages]);
  return null;
}

function ChatRuntime({
  activeId,
  initialMessages,
  onFinished,
}: {
  activeId: string;
  initialMessages: any[];
  onFinished: () => void;
}) {
  const agent = useMemo(
    () =>
      new HttpAgent({
        url: "/api/agent",
        threadId: activeId,
        initialMessages,
        fetch: (input, init) => {
          const headers = new Headers(init?.headers);
          headers.set("X-CSRF-Token", getCsrfToken());
          return fetch(input, { ...init, credentials: "include", headers });
        },
      }),
    [activeId, initialMessages],
  );
  const runtime = useAgUiRuntime({
    agent,
    unstable_enableMessageQueue: true,
    joinAdjacentAssistantMessages: true,
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <InitialMessages messages={initialMessages} />
      <ThreadRunner onFinished={onFinished} />
    </AssistantRuntimeProvider>
  );
}

function ThreadRunner({ onFinished }: { onFinished: () => void }) {
  const isRunning = useAuiState((state) => state.thread.isRunning);
  const wasRunning = useRef(false);

  useEffect(() => {
    if (wasRunning.current && !isRunning) onFinished();
    wasRunning.current = isRunning;
  }, [isRunning, onFinished]);

  return (
    <AssistantThread
      welcomeMessage="Ask about TAIC, ATSB, and TSB transport accident investigations. I can search reports, compare safety issues, and analyse recommendations."
      suggestions={WELCOME_SUGGESTIONS.map((suggestion) => suggestion.prompt)}
    />
  );
}

/** Render the chat page for a new or existing conversation. */
export function ChatPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [activeId, setActiveId] = useState<string | null>(id ?? null);
  const [title, setTitle] = useState("");
  const [lastUpdated, setLastUpdated] = useState("");
  const [copiedId, setCopiedId] = useState(false);
  const [initialMessages, setInitialMessages] = useState<any[]>([]);
  const [conversations, setConversations] = useState<ChatConversationMeta[]>([]);
  const [conversationSearch, setConversationSearch] = useState("");
  const [loadingList, setLoadingList] = useState(true);
  const [loadingConversation, setLoadingConversation] = useState(false);
  const [error, setError] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<ChatConversationMeta | null>(null);
  const locallyCreated = useRef<Set<string>>(new Set());

  const visibleConversations = useMemo(() => {
    const query = conversationSearch.trim().toLowerCase();
    if (!query) return conversations;
    return conversations.filter((conversation) =>
      fuzzyMatch(
        `${conversation.conversation_title || ""} ${conversation.id}`,
        query,
      ),
    );
  }, [conversationSearch, conversations]);

  const loadConversations = useCallback(async () => {
    try {
      const response = await appFetch<{ rows: ChatConversationMeta[] }>("/conversations");
      setConversations(response.rows || []);
    } catch (caught) {
      console.error(caught);
    } finally {
      setLoadingList(false);
    }
  }, []);

  const refreshConversation = useCallback(async (conversationId: string) => {
    try {
      const response = await appFetch<{
        conversation: ChatConversationMeta;
        transcript: TranscriptItem[];
      }>(`/conversations/${encodeURIComponent(conversationId)}`);
      setTitle(response.conversation?.conversation_title || "");
      setLastUpdated(response.conversation?.last_updated || "");
    } catch {
      // A brand-new thread has no saved conversation yet.
    }
  }, []);

  useEffect(() => {
    loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    if (!id) {
      const next = crypto.randomUUID();
      locallyCreated.current.add(next);
      setActiveId(next);
      setTitle("");
      setLastUpdated("");
      setInitialMessages([]);
      navigate(`/chat/${next}`, { replace: true });
      return;
    }
    setActiveId(id);
    setCopiedId(false);
  }, [id, navigate]);

  useEffect(() => {
    if (!activeId) return;
    if (locallyCreated.current.has(activeId)) {
      setLoadingConversation(false);
      setTitle("");
      setLastUpdated("");
      setInitialMessages([]);
      return;
    }
    let cancelled = false;
    setLoadingConversation(true);
    setError("");
    appFetch<{
      conversation: ChatConversationMeta;
      transcript: TranscriptItem[];
    }>(`/conversations/${encodeURIComponent(activeId)}`)
      .then((response) => {
        if (cancelled) return;
        setTitle(response.conversation?.conversation_title || "");
        setLastUpdated(response.conversation?.last_updated || "");
        setInitialMessages(transcriptToAgui(response.transcript || []));
      })
      .catch((caught: any) => {
        if (cancelled) return;
        if (caught?.status === 404) {
          setTitle("");
          setLastUpdated("");
          setInitialMessages([]);
          return;
        }
        setError(caught instanceof Error ? caught.message : String(caught));
      })
      .finally(() => {
        if (!cancelled) setLoadingConversation(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeId]);

  const handleRunFinished = useCallback(() => {
    if (activeId) {
      locallyCreated.current.delete(activeId);
      refreshConversation(activeId);
    }
    loadConversations();
  }, [activeId, loadConversations, refreshConversation]);

  function newConversation() {
    const next = crypto.randomUUID();
    locallyCreated.current.add(next);
    setTitle("");
    setLastUpdated("");
    setCopiedId(false);
    setInitialMessages([]);
    setError("");
    navigate(`/chat/${next}`);
  }

  async function shareConversationId() {
    if (!activeId) return;
    const message = [
      `Conversation: ${title || "Untitled"}`,
      `ID: ${activeId}`,
      `Last message date: ${lastUpdated || "Unknown"}`,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(message);
      setCopiedId(true);
      window.setTimeout(() => setCopiedId(false), 2000);
    } catch {
      setError("Could not copy conversation details to the clipboard.");
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    const target = deleteTarget;
    setDeleteTarget(null);
    try {
      await appFetch(`/conversations/${encodeURIComponent(target.id)}/delete`, {
        method: "POST",
      });
      if (activeId === target.id) newConversation();
      await loadConversations();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  return (
    <div className="chat-layout">
      <aside className="chat-sidebar" aria-label="Conversations">
        <div className="sidebar-head">
          <h2>Conversations</h2>
          <button type="button" className="small" onClick={newConversation}>
            <Plus size={14} /> New
          </button>
        </div>
        {loadingList ? (
          <SkeletonList rows={6} />
        ) : (
          <>
            <div className="conversation-search">
              <Search size={14} aria-hidden="true" />
              <input
                value={conversationSearch}
                onChange={(event) => setConversationSearch(event.target.value)}
                placeholder="Search conversations…"
                aria-label="Search conversations"
              />
            </div>
            <div className="conversation-list">
              {visibleConversations.map((conversation) => (
              <div
                key={conversation.id}
                className={`conversation-item ${conversation.id === activeId ? "active" : ""}`}
              >
                <button
                  type="button"
                  className="conversation-load"
                  onClick={() => {
                    locallyCreated.current.delete(conversation.id);
                    navigate(`/chat/${conversation.id}`);
                  }}
                >
                  <div className="conversation-title">
                    {conversation.conversation_title || "Untitled"}
                  </div>
                  <div className="muted small">{conversation.last_updated}</div>
                </button>
                <button
                  type="button"
                  className="danger small icon-btn"
                  title="Delete conversation"
                  aria-label={`Delete ${conversation.conversation_title || "conversation"}`}
                  onClick={() => setDeleteTarget(conversation)}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
              {!conversations.length && (
                <div className="muted small">No conversations yet.</div>
              )}
              {conversations.length > 0 && !visibleConversations.length && (
                <div className="muted small">No matching conversations.</div>
              )}
            </div>
          </>
        )}
      </aside>

      <section className="chat-main">
        <div className="chat-header">
          <div>
            <h1>{title || "TAIC Smart Assistant"}</h1>
          </div>
          <div className="chat-header-actions">
            {activeId && title && (
              <>
                <button
                  type="button"
                  className="secondary small"
                  onClick={() => void shareConversationId()}
                  title="Copy conversation title, ID, and last message date"
                >
                  <Share2 size={14} /> {copiedId ? "Copied!" : "Share ID"}
                </button>
                <a
                  className="button secondary small"
                  href={`/api/conversations/${encodeURIComponent(activeId)}/transcript.pdf`}
                  download
                  title="Download PDF transcript"
                >
                  <Download size={14} /> PDF
                </a>
              </>
            )}
          </div>
        </div>

        {error && (
          <div className="notice error-text" role="alert">
            {error}
          </div>
        )}

        {loadingConversation ? (
          <Loading label="Loading conversation…" />
        ) : (
          <div className="assistant-thread">
            {activeId && (
              <ChatRuntime
                key={activeId}
                activeId={activeId}
                initialMessages={initialMessages}
                onFinished={handleRunFinished}
              />
            )}
          </div>
        )}
      </section>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete conversation?"
        message={`"${deleteTarget?.conversation_title || "Untitled"}" will be removed from your conversation list.`}
        confirmLabel="Delete"
        danger
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}
