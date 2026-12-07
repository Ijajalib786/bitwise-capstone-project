import { useState } from "react";

import type { Draft } from "../api/types";

export default function ClarificationPanel({ draft }: { draft: Draft }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(`Subject: ${draft.subject}\n\n${draft.body}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard not available */
    }
  }
  return (
    <div className="space-y-2 text-sm">
      <p className="text-xs text-slate-600">
        This is a draft only. ScriptSmith does not send email; copy it and send it yourself if you want to.
      </p>
      <p>
        <span className="text-slate-500">Subject: </span>
        <b>{draft.subject}</b>
      </p>
      <pre className="whitespace-pre-wrap break-words rounded-md bg-slate-50 p-3 font-sans">{draft.body}</pre>
      <button type="button" onClick={copy} className="rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100">
        {copied ? "Copied" : "Copy draft"}
      </button>
    </div>
  );
}
