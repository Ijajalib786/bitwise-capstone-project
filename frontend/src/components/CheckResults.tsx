import type { SandboxReport, StaticReport } from "../api/types";

function Rows({ title, rows }: { title: string; rows: Record<string, unknown>[] }) {
  if (rows.length === 0) return null;
  const columns = Object.keys(rows[0]);
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-slate-700">
        {title} ({rows.length} row{rows.length === 1 ? "" : "s"})
      </summary>
      <div className="mt-1 overflow-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c} className="border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-left font-medium">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {columns.map((c) => (
                  <td key={c} className="border border-slate-200 px-1.5 py-0.5 tabular-nums">
                    {String(row[c] ?? "")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export default function CheckResults({
  report,
  sandbox,
}: {
  report: StaticReport | null;
  sandbox: SandboxReport | null;
}) {
  return (
    <div className="space-y-4 text-sm">
      <div>
        <h3 className="mb-1 font-medium">
          Safety checks{" "}
          {report && (
            <span className={report.passed ? "text-green-800" : "text-red-800"}>
              {report.passed ? "✓ passed" : "✕ failed"}
            </span>
          )}
        </h3>
        {!report ? (
          <p className="text-slate-500">Not run.</p>
        ) : (
          <ul className="space-y-0.5">
            {report.checks.map((c, i) => (
              <li key={i} className={c.passed ? "text-slate-700" : "text-red-800"}>
                <span aria-hidden="true">{c.passed ? "✓" : "✕"}</span> <span className="font-mono text-xs">{c.rule}</span>
                {c.detail && <span className="text-slate-600"> — {c.detail}</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h3 className="mb-1 font-medium">
          Sandbox trial{" "}
          {sandbox && (
            <span className={sandbox.passed ? "text-green-800" : "text-red-800"}>
              {sandbox.passed ? "✓ passed" : "✕ failed"}
            </span>
          )}
        </h3>
        {!sandbox ? (
          <p className="text-slate-500">Not run.</p>
        ) : (
          <div className="space-y-1">
            <p className="tabular-nums">
              Expected {sandbox.expected_rows} row(s), changed {sandbox.actual_rows}. The trial is always rolled back.
            </p>
            {sandbox.error && <p className="text-red-800">Error: {sandbox.error}</p>}
            <Rows title="Rows before" rows={sandbox.before} />
            <Rows title="Rows after (rolled back afterwards)" rows={sandbox.after} />
          </div>
        )}
      </div>
    </div>
  );
}
