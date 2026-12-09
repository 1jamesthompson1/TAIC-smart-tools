import { ChevronRight, Wrench } from "lucide-react";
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

/** Collapsible card shared by the chat and admin transcript views. */
export function ActivityStepCard({ step }: { step: ActivityStepView }) {
  return (
    <details className="tool-step" open={step.running}>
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
            <pre className="tool-output">{step.output || "(no output)"}</pre>
            {step.callId && (
              <div className="muted small mono">Call ID: {step.callId}</div>
            )}
          </>
        )}
      </div>
    </details>
  );
}
