import type { DecisionRow } from "../api/types";

export default function DecisionHistory({ decisions }: { decisions: DecisionRow[] }) {
  if (decisions.length === 0) return <p className="text-sm text-slate-500">No decisions yet.</p>;
  return (
    <div className="overflow-auto">
      <table className="w-full border-collapse text-left text-xs">
        <thead>
          <tr className="text-slate-600">
            {["Time", "Reviewer", "Decision", "Outcome", "Details"].map((h) => (
              <th key={h} className="border-b border-slate-200 bg-slate-50 px-2 py-1 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {decisions.map((d) => (
            <tr key={d.id} className="align-top">
              <td className="border-b border-slate-100 px-2 py-1 tabular-nums">{new Date(d.ts).toLocaleString()}</td>
              <td className="border-b border-slate-100 px-2 py-1">{d.reviewer}</td>
              <td className="border-b border-slate-100 px-2 py-1">{d.kind}</td>
              <td className={`border-b border-slate-100 px-2 py-1 ${d.outcome === "refused" ? "text-red-800" : ""}`}>
                {d.outcome}
              </td>
              <td className="border-b border-slate-100 px-2 py-1">
                {[d.reason, d.note, d.detail].filter(Boolean).join(" · ")}
                {d.edits.length > 0 && (
                  <ul>
                    {d.edits.map((e, i) => (
                      <li key={i} className="font-mono">
                        {e.record === null ? "shared" : `row ${e.record + 1}`}.{e.field} → {String(e.value)}
                      </li>
                    ))}
                  </ul>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
