import { useState } from "react";
import { buttonClass, inputClass, primaryButtonClass } from "./context";
import type { AvailableTransition, FormEvent } from "./types";

export type WorkflowActionsProps = {
  /** `workflow.availableTransitions` of the runtime: what this user can do now. */
  transitions: AvailableTransition[];
  onTransition: (action: string, comment?: string) => void | Promise<void>;
  busy?: boolean;
  error?: string | null;
};

/** Buttons for the workflow transitions open to the user, with a comment box. */
export function WorkflowActions({ transitions, onTransition, busy = false, error }: WorkflowActionsProps) {
  const [comment, setComment] = useState("");
  const [missing, setMissing] = useState<string>();
  if (!transitions.length) return null;
  const needsComment = transitions.some((transition) => transition.requireComment);

  function run(transition: AvailableTransition) {
    if (transition.requireComment && !comment.trim()) {
      return setMissing(`A comment is required to ${transition.label.toLowerCase()}.`);
    }
    setMissing(undefined);
    void onTransition(transition.action, comment.trim() || undefined);
  }

  return (
    <div className="space-y-3">
      <label className="block text-sm font-medium text-slate-800" htmlFor="workflow-comment">
        Comment{needsComment ? "" : " (optional)"}
      </label>
      <textarea
        id="workflow-comment"
        className={inputClass}
        rows={2}
        value={comment}
        onChange={(event) => setComment(event.target.value)}
        aria-invalid={Boolean(missing)}
      />
      {(missing || error) && (
        <p role="alert" className="text-sm text-red-600">
          {missing || error}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        {transitions.map((transition, index) => (
          <button
            key={transition.action}
            type="button"
            className={index === 0 ? primaryButtonClass : buttonClass}
            disabled={busy}
            onClick={() => run(transition)}
          >
            {transition.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** The audit trail of an instance, oldest first. */
export function WorkflowHistory({ events }: { events: FormEvent[] }) {
  return (
    <ol className="space-y-3">
      {events.map((event) => (
        <li key={event.id} className="border-l-2 border-slate-200 pl-3 text-sm">
          <div className="text-slate-900">
            <span className="font-medium">{event.action ?? event.eventType}</span>
            {event.toState && event.fromState !== event.toState && <span className="text-slate-600"> → {event.toState}</span>}
          </div>
          <div className="text-xs text-slate-500">
            {event.actor} · {new Date(event.occurredAt).toLocaleString()}
          </div>
          {event.comment && <p className="mt-1 text-slate-700">“{event.comment}”</p>}
        </li>
      ))}
    </ol>
  );
}
