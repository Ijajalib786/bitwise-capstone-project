import { useState } from "react";

export default function SqlViewer({ sql, problems }: { sql: string | null; problems: string[] }) {
  const [copied, setCopied] = useState(false);
  if (!sql) {
    return (
      <div className="space-y-1 text-sm">
        <p className="text-slate-600">No script was generated.</p>
        {problems.map((p, i) => (
          <p key={i} className="text-red-800">
            ✕ {p}
          </p>
        ))}
      </div>
    );
  }
  const rollsBack = /ROLLBACK;?\s*$/i.test(sql.trim());
  async function copy() {
    try {
      await navigator.clipboard.writeText(sql ?? "");
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard not available */
    }
  }
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs">
        <span className={rollsBack ? "text-green-800" : "font-semibold text-red-800"}>
          {rollsBack
            ? "✓ Ends in ROLLBACK: nothing is committed. Only a person changes it to COMMIT, outside this tool."
            : "▲ This script does not end in ROLLBACK."}
        </span>
        <button type="button" onClick={copy} className="rounded border border-slate-300 px-2 py-0.5 hover:bg-slate-100">
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      {problems.map((p, i) => (
        <p key={i} className="text-sm text-red-800">
          ✕ {p}
        </p>
      ))}
      <pre className="max-h-96 overflow-auto rounded-md bg-slate-900 p-3 font-mono text-xs leading-relaxed text-slate-100">
        {sql}
      </pre>
    </div>
  );
}
