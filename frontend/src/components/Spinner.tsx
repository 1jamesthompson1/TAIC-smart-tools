/**
 * Loading indicators and skeleton placeholders used across the SPA.
 *
 * @module
 */
import { Loader2 } from "lucide-react";

/** Render a spinning loader with an optional accessible label. */
export function Spinner({ size = 18, label }: { size?: number; label?: string }) {
  return (
    <span className="spinner-wrap" role="status" aria-live="polite">
      <Loader2 className="spinner" size={size} aria-hidden="true" />
      {label && <span className="spinner-label">{label}</span>}
    </span>
  );
}

/** Render a centred loading block with a message. */
export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="loading-block" role="status" aria-live="polite">
      <Spinner size={22} />
      <span>{label}</span>
    </div>
  );
}

/** Render animated dots indicating that the assistant is working. */
export function TypingIndicator({ label = "Thinking…" }: { label?: string }) {
  return (
    <div className="typing-indicator" role="status" aria-live="polite">
      <span className="typing-dots" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
      <span>{label}</span>
    </div>
  );
}

/** Render skeleton rows for a table or grid while data loads. */
export function SkeletonRows({ rows = 5, columns = 5 }: { rows?: number; columns?: number }) {
  return (
    <div className="skeleton-rows" role="status" aria-label="Loading">
      {Array.from({ length: rows }).map((_, row) => (
        <div className="skeleton-row" key={row}>
          {Array.from({ length: columns }).map((_, col) => (
            <span className="skeleton" key={col} />
          ))}
        </div>
      ))}
    </div>
  );
}

/** Render skeleton list items while a sidebar or list loads. */
export function SkeletonList({ rows = 5 }: { rows?: number }) {
  return (
    <div className="skeleton-list" role="status" aria-label="Loading">
      {Array.from({ length: rows }).map((_, row) => (
        <div className="skeleton-list-item" key={row}>
          <span className="skeleton skeleton-title" />
          <span className="skeleton skeleton-line" />
        </div>
      ))}
    </div>
  );
}
