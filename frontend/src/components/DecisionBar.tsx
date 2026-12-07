import { useState } from "react";

import type { FullDetail } from "../api/types";

type Panel = null | "reject" | "clarify" | "approve";

export default function DecisionBar({
  detail,
  reviewer,
  onReviewer,
  pendingCount,
  busy,
  onApprove,
  onApplyEdits,
  onDiscard,
  onReject,
  onClarify,
}: {
  detail: FullDetail;
  reviewer: string;
  onReviewer: (name: string) => void;
  pendingCount: number;
  busy: boolean;
  onApprove: () => void;
  onApplyEdits: () => void;
  onDiscard: () => void;
  onReject: (reason: string) => void;
  onClarify: (note: string) => void;
}) {
  const [panel, setPanel] = useState<Panel>(null);
  const [text, setText] = useState("");
  const named = reviewer.trim().length > 0;
  const hasEdits = pendingCount > 0;
  const editsLeft = detail.edits_left ?? 0;

  const approveBlock = !named
    ? "Enter your name to decide."
    : hasEdits
      ? "Apply or discard your edits first."
      : !detail.can_approve
        ? (detail.blocked_reason ?? "The server does not allow approval of this script.")
        : null;

  const open = (next: Panel) => {
    setText("");
    setPanel(panel === next ? null : next);
  };
  const button = "rounded-md px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="sticky bottom-0 z-10 space-y-2 rounded-lg border border-slate-300 bg-white p-3 shadow-lg">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor="reviewer" className="block text-xs font-medium text-slate-600">
            Reviewer name
          </label>
          <input
            id="reviewer"
            value={reviewer}
            onChange={(e) => onReviewer(e.target.value)}
            className="mt-0.5 w-44 rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Your name"
            maxLength={100}
          />
        </div>
        <button
          type="button"
          disabled={busy || approveBlock !== null}
          onClick={() => open("approve")}
          className={`${button} bg-green-700 text-white hover:bg-green-800`}
        >
          Approve
        </button>
        <button
          type="button"
          disabled={busy || !named || !hasEdits || editsLeft <= 0}
          onClick={onApplyEdits}
          className={`${button} bg-blue-600 text-white hover:bg-blue-700`}
        >
          Apply edits{hasEdits ? ` (${pendingCount})` : ""}
        </button>
        {hasEdits && (
          <button type="button" disabled={busy} onClick={onDiscard} className={`${button} border border-slate-300`}>
            Discard edits
          </button>
        )}
        <button
          type="button"
          disabled={busy || !named}
          onClick={() => open("reject")}
          className={`${button} border border-red-300 text-red-800 hover:bg-red-50`}
        >
          Reject…
        </button>
        <button
          type="button"
          disabled={busy || !named}
          onClick={() => open("clarify")}
          className={`${button} border border-slate-300 hover:bg-slate-100`}
        >
          Request clarification…
        </button>
        <span className="ml-auto text-xs text-slate-500 tabular-nums">Edits left: {editsLeft}</span>
      </div>

      {approveBlock && (
        <p className="text-xs text-amber-800" role="note">
          Approve is unavailable: {approveBlock}
        </p>
      )}

      {panel === "approve" && (
        <div className="flex flex-wrap items-center gap-2 rounded-md bg-green-50 p-2 text-sm" role="dialog" aria-label="Confirm approval">
          <span>Approve this script as {reviewer.trim()}? A package (.sql and report) will be written. Nothing is run on any database.</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setPanel(null);
              onApprove();
            }}
            className={`${button} bg-green-700 text-white`}
          >
            Confirm approval
          </button>
          <button type="button" onClick={() => setPanel(null)} className={`${button} border border-slate-300`}>
            Cancel
          </button>
        </div>
      )}

      {(panel === "reject" || panel === "clarify") && (
        <div className="space-y-2 rounded-md bg-slate-50 p-2" role="dialog" aria-label={panel === "reject" ? "Reject" : "Request clarification"}>
          <label htmlFor="reason" className="block text-sm font-medium">
            {panel === "reject" ? "Reason for rejecting (required)" : "What should the sender clarify? (required)"}
          </label>
          <textarea
            id="reason"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            maxLength={1000}
            className="block w-full rounded border border-slate-300 p-2 text-sm"
          />
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy || text.trim().length === 0}
              onClick={() => {
                const value = text.trim();
                setPanel(null);
                if (panel === "reject") onReject(value);
                else onClarify(value);
              }}
              className={`${button} ${panel === "reject" ? "bg-red-700 text-white" : "bg-blue-600 text-white"}`}
            >
              {panel === "reject" ? "Reject request" : "Draft clarification email"}
            </button>
            <button type="button" onClick={() => setPanel(null)} className={`${button} border border-slate-300`}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
