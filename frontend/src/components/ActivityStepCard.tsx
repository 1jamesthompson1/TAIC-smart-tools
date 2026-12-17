import { ChevronRight, Wrench } from "lucide-react";
import type { ReactNode } from "react";
import { Spinner } from "./Spinner";

/**
 * Normalised view of one reasoning or tool-call step.
 *
 * Both the live assistant thread (assistant-ui parts) and the admin transcript
 * (stored activity steps) map their own data into this shape.
 */
export interface ActivityStepView {
  kind: "reasoning" | "tool";
  title: string;
  content?: string;
  arguments?: string;
  output?: string;
  callId?: string;
  running?: boolean;
}

const TABLE_PATTERN = /<table\b[\s\S]*?<\/table>/gi;
const MAX_TABLE_ROWS = 200;

interface ParsedTable {
  headers: string[];
  rows: string[][];
  total: number;
  truncated: boolean;
}

/**
 * Parse an HTML table into plain text cells.
 *
 * DOMParser creates an inert document: no scripts run. Only `textContent` is
 * read, so no tool-supplied markup is ever injected into the page.
 */
function parseTable(html: string): ParsedTable | null {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const table = doc.querySelector("table");
  if (!table) return null;

  const headerCells = [...table.querySelectorAll("thead tr:last-child th")];
  let headers = headerCells.map((cell) => cell.textContent?.trim() ?? "");
  const bodyRows = [...table.querySelectorAll("tbody tr")].map((row) =>
    [...row.querySelectorAll("td, th")].map((cell) => cell.textContent?.trim() ?? ""),
  );
  if (!headers.length && bodyRows.length) headers = bodyRows.shift() ?? [];

  const rows = bodyRows.slice(0, MAX_TABLE_ROWS);
  return {
    headers,
    rows,
    total: bodyRows.length,
    truncated: bodyRows.length > rows.length,
  };
}

function ResultTable({ table }: { table: ParsedTable }) {
  return (
    <div className="tool-table-wrap">
      <table className="tool-table">
        {table.headers.length > 0 && (
          <thead>
            <tr>
              {table.headers.map((header, index) => (
                <th key={`${header}-${index}`}>{header}</th>
              ))}
            </tr>
          </thead>
        )}
        <tbody>
          {table.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {table.truncated && (
        <div className="muted small">
          Showing {table.rows.length} of {table.total} rows.
        </div>
      )}
    </div>
  );
}

/**
 * Render tool output, converting embedded HTML tables into safe React tables.
 *
 * Everything outside a table stays in a `<pre>` block. Tables are rebuilt from
 * parsed text rather than injected as HTML.
 */
export function ToolOutput({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let lastIndex = 0;
  let blockIndex = 0;

  for (const match of text.matchAll(TABLE_PATTERN)) {
    const start = match.index ?? 0;
    const before = text.slice(lastIndex, start);
    if (before.trim()) {
      blocks.push(
        <pre className="tool-output" key={`text-${blockIndex++}`}>
          {before}
        </pre>,
      );
    }
    const parsed = parseTable(match[0]);
    blocks.push(
      parsed ? (
        <ResultTable table={parsed} key={`table-${blockIndex++}`} />
      ) : (
        <pre className="tool-output" key={`text-${blockIndex++}`}>
          {match[0]}
        </pre>
      ),
    );
    lastIndex = start + match[0].length;
  }

  const tail = text.slice(lastIndex);
  if (tail.trim() || blocks.length === 0) {
    blocks.push(
      <pre className="tool-output" key={`text-${blockIndex++}`}>
        {tail}
      </pre>,
    );
  }

  return <div className="tool-output-blocks">{blocks}</div>;
}

/** Collapsible card shared by the chat and admin transcript views. */
export function ActivityStepCard({ step }: { step: ActivityStepView }) {
  return (
    <details
      className={step.kind === "reasoning" ? "tool-step reasoning-step" : "tool-step"}
      open={step.running}
    >
      <summary>
        <ChevronRight className="chev" size={14} aria-hidden="true" />
        {step.kind === "tool" && <Wrench size={13} />}
        <span className="tool-name">{step.title}</span>
        {step.kind === "tool" && step.arguments && (
          <span className="tool-preview" title={step.arguments}>
            {step.arguments}
          </span>
        )}
        {step.running && (
          <span className="tool-status">
            <Spinner size={12} /> running…
          </span>
        )}
      </summary>
      <div className="tool-body">
        {step.kind === "reasoning" ? (
          <>
            <div className="tool-label">Planning</div>
            <pre className="tool-output">{step.content || "(no content)"}</pre>
          </>
        ) : (
          <>
            <div className="tool-label">Arguments</div>
            <pre className="tool-args">{step.arguments || "(none)"}</pre>
            <div className="tool-label">Output</div>
            <ToolOutput text={step.output || "(no output)"} />
            {step.callId && (
              <div className="muted small mono">Call ID: {step.callId}</div>
            )}
          </>
        )}
      </div>
    </details>
  );
}
