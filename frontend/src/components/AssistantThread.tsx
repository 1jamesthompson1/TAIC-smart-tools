/**
 * Assistant chat thread built on assistant-ui primitives.
 *
 * Renders Markdown messages, grouped reasoning/tool activity, the composer,
 * steering controls, and queued messages.
 *
 * @module
 */
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ActionBarPrimitive,
  ChainOfThoughtPrimitive,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAui,
  useAuiState,
  type PartState,
  type TextMessagePartProps,
} from "@assistant-ui/react";
import { useComposerSend } from "@assistant-ui/core/react";
import { ChevronRight, Send, Square } from "lucide-react";
import { appFetch } from "../api";
import { ActivityStepCard } from "./ActivityStepCard";
import { Spinner, TypingIndicator } from "./Spinner";

type ToolPart = Extract<PartState, { type: "tool-call" }>;
type ReasoningPartState = Extract<PartState, { type: "reasoning" }>;
type ActivityPart = ToolPart | ReasoningPartState;

type ActivityBlock =
  | { type: "reasoning"; text: string; running: boolean }
  | { type: "tool"; part: ToolPart };

function MarkdownText({ text, status }: TextMessagePartProps) {
  return (
    <div className="markdown-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text ?? ""}</ReactMarkdown>
      {status?.type === "running" && <span className="streaming-cursor" aria-hidden="true" />}
    </div>
  );
}

/**
 * Collapse each run of consecutive reasoning parts into one block while
 * keeping tool calls in their original order.
 */
function groupActivityParts(parts: readonly ActivityPart[]): ActivityBlock[] {
  const blocks: ActivityBlock[] = [];
  let reasoningText: string[] = [];
  let reasoningRunning = false;

  const flushReasoning = () => {
    if (reasoningText.length > 0) {
      blocks.push({
        type: "reasoning",
        text: reasoningText.join("\n\n"),
        running: reasoningRunning,
      });
    }
    reasoningText = [];
    reasoningRunning = false;
  };

  for (const part of parts) {
    if (part.type === "reasoning") {
      if (!part.text) continue;
      reasoningText.push(part.text);
      reasoningRunning = reasoningRunning || part.status?.type === "running";
      continue;
    }
    flushReasoning();
    blocks.push({ type: "tool", part });
  }
  flushReasoning();
  return blocks;
}

function ReasoningBlock({ text, running }: { text: string; running: boolean }) {
  if (!text) return null;
  return (
    <ActivityStepCard
      step={{
        kind: "reasoning",
        title: "Reasoning",
        content: text,
        running,
      }}
    />
  );
}

function ToolCard({ toolName, args, argsText, result, status }: ToolPart) {
  let argumentText = argsText;
  if (!argumentText) {
    try {
      argumentText = typeof args === "string" ? args : JSON.stringify(args ?? {}, null, 2);
    } catch {
      argumentText = String(args ?? "");
    }
  }
  let resultText = "";
  if (result !== undefined && result !== null) {
    try {
      resultText = typeof result === "string" ? result : JSON.stringify(result, null, 2);
    } catch {
      resultText = String(result);
    }
  }
  return (
    <ActivityStepCard
      step={{
        kind: "tool",
        title: toolName || "Tool",
        arguments: argumentText,
        output: resultText,
        running: status?.type === "running",
      }}
    />
  );
}

/**
 * One collapsible activity block per assistant turn, containing every
 * reasoning and tool-call part in that turn.
 */
function ActivityChain() {
  const aui = useAui();
  const collapsed = useAuiState((state) => state.chainOfThought.collapsed);
  const status = useAuiState((state) => state.chainOfThought.status);
  const parts = useAuiState((state) => state.chainOfThought.parts);
  const wasRunning = useRef(false);
  const running = status?.type === "running";

  useEffect(() => {
    if (running) {
      if (!wasRunning.current) aui.chainOfThought.setCollapsed(false);
      wasRunning.current = true;
      return;
    }
    if (wasRunning.current) {
      wasRunning.current = false;
      aui.chainOfThought.setCollapsed(true);
    }
  }, [aui, running]);

  const blocks = groupActivityParts(parts);
  if (!blocks.length) return null;

  const names = [
    ...new Set(
      parts.map((part) =>
        part.type === "reasoning" ? "Planning" : part.toolName || "Tool",
      ),
    ),
  ];
  const count = parts.length;
  return (
    <ChainOfThoughtPrimitive.Root className="activity-group">
      <ChainOfThoughtPrimitive.AccordionTrigger className="activity-summary">
        <ChevronRight className="chev" size={14} aria-hidden="true" />
        <span className="activity-icon" aria-hidden="true">
          ⚙️
        </span>
        <span>
          {count} {count === 1 ? "step" : "steps"}
        </span>
        <span className="activity-names">
          {names.slice(0, 4).join(" · ")}
          {names.length > 4 ? ` +${names.length - 4}` : ""}
        </span>
        {running && <Spinner size={12} />}
      </ChainOfThoughtPrimitive.AccordionTrigger>
      {!collapsed && (
        <div className="activity-body">
          {blocks.map((block, index) =>
            block.type === "reasoning" ? (
              <ReasoningBlock
                key={`reasoning-${index}`}
                text={block.text}
                running={block.running}
              />
            ) : (
              <ToolCard key={block.part.toolCallId || `tool-${index}`} {...block.part} />
            ),
          )}
        </div>
      )}
    </ChainOfThoughtPrimitive.Root>
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="chat-message user">
      <div className="chat-meta">
        <span className="role">You</span>
      </div>
      <MessagePrimitive.Parts
        components={{
          Text: MarkdownText,
        }}
      />
      <ActionBarPrimitive.Root
        hideWhenRunning
        autohide="never"
        className="message-actions"
      >
        <ActionBarPrimitive.Edit
          className="small secondary"
          title="Edit this message and remove everything after it"
        >
          Edit / undo
        </ActionBarPrimitive.Edit>
      </ActionBarPrimitive.Root>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="chat-message assistant">
      <div className="chat-meta">
        <span className="role">TAIC assistant</span>
      </div>
      <MessagePrimitive.Parts
        components={{
          Text: MarkdownText,
          ChainOfThought: ActivityChain,
        }}
      />
      <ActionBarPrimitive.Root
        hideWhenRunning
        autohide="not-last"
        className="message-actions"
      >
        <ActionBarPrimitive.Copy className="small secondary" title="Copy response">
          Copy
        </ActionBarPrimitive.Copy>
      </ActionBarPrimitive.Root>
    </MessagePrimitive.Root>
  );
}

function EditComposer() {
  const { id } = useParams();
  const { send, disabled } = useComposerSend();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function save() {
    if (saving || disabled) return;
    if (!id) {
      send();
      return;
    }
    setSaving(true);
    setError("");
    try {
      await appFetch(`/conversations/${encodeURIComponent(id)}/reset-thread`, {
        method: "POST",
      });
      send();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      setSaving(false);
    }
  }

  return (
    <ComposerPrimitive.Root className="taic-composer edit">
      <ComposerPrimitive.Input
        className="taic-composer-input"
        rows={2}
        submitMode="none"
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void save();
          }
        }}
      />
      {error && (
        <div className="notice error-text" role="alert">
          {error}
        </div>
      )}
      <div className="taic-composer-actions">
        <ComposerPrimitive.Cancel className="secondary small">Cancel</ComposerPrimitive.Cancel>
        <button type="button" className="small" disabled={disabled || saving} onClick={save}>
          {saving ? "Saving…" : "Save"}
        </button>
      </div>
    </ComposerPrimitive.Root>
  );
}

function Composer() {
  const aui = useAui();
  const isRunning = useAuiState((state) => state.thread.isRunning);
  const text = useAuiState((state) => state.composer.text);
  const canSend = text.trim().length > 0;

  function submit() {
    if (canSend) aui.composer.send({ steer: isRunning });
  }

  return (
    <ComposerPrimitive.Root className="taic-composer">
      <ComposerPrimitive.Input
        className="taic-composer-input"
        placeholder="Ask about transport accident investigations…"
        rows={2}
        submitMode="none"
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            submit();
          }
        }}
      />
      <div className="taic-composer-actions">
        {isRunning && (
          <button type="button" className="secondary" onClick={() => aui.thread.cancelRun()}>
            <Square size={14} /> Stop
          </button>
        )}
        <button type="button" disabled={!canSend} onClick={submit}>
          <Send size={14} /> {isRunning ? "Steer" : "Send"}
        </button>
      </div>
    </ComposerPrimitive.Root>
  );
}

/** Show queued or steering messages immediately, before the run accepts them. */
function QueuedMessages() {
  const queue = useAuiState((state) => state.composer.queue);
  if (!queue.length) return null;
  return (
    <>
      {queue.map((item) => {
        const text = item.parts
          .map((part) => (part.type === "text" ? part.text : ""))
          .join("");
        return (
          <div className="chat-message user pending" key={item.id}>
            <div className="chat-meta">
              <span className="role">You</span>
              <span className="pending-label">Sending…</span>
            </div>
            <div className="markdown-body">{text}</div>
          </div>
        );
      })}
    </>
  );
}

function ThreadStatus() {
  const isRunning = useAuiState((state) => state.thread.isRunning);
  const isLoading = useAuiState((state) => state.thread.isLoading);
  if (!isRunning && !isLoading) return null;
  return (
    <div className="taic-thread-status">
      <TypingIndicator label={isLoading ? "Loading thread…" : "Assistant is working…"} />
    </div>
  );
}

/** Render the assistant thread, empty-state suggestions, and composer. */
export function AssistantThread({
  welcomeMessage,
  suggestions,
}: {
  welcomeMessage: string;
  suggestions: string[];
}) {
  return (
    <ThreadPrimitive.Root className="taic-thread">
      <ThreadPrimitive.Viewport className="taic-thread-viewport">
        <ThreadPrimitive.Empty>
          <div className="chat-empty">
            <h2>TAIC Smart Assistant</h2>
            <p>{welcomeMessage}</p>
            <div className="examples">
              {suggestions.map((prompt) => (
                <ThreadPrimitive.Suggestion
                  key={prompt}
                  prompt={prompt}
                  send
                  className="example"
                >
                  {prompt}
                </ThreadPrimitive.Suggestion>
              ))}
            </div>
          </div>
        </ThreadPrimitive.Empty>
        <ThreadPrimitive.Messages
          components={{
            UserMessage,
            AssistantMessage,
            EditComposer,
          }}
        />
        <QueuedMessages />
        <ThreadStatus />
      </ThreadPrimitive.Viewport>
      <ThreadPrimitive.ViewportFooter className="taic-composer-wrap">
        <Composer />
      </ThreadPrimitive.ViewportFooter>
    </ThreadPrimitive.Root>
  );
}
