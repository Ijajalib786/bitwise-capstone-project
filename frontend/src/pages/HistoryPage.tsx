import { useCallback, useEffect, useState } from "react";

import { ApiError, listRequests, packageUrl } from "../api/client";
import type { RequestList } from "../api/types";
import Banner from "../components/Banner";
import StatusBadge, { statusLabel } from "../components/StatusBadge";
import { hrefs } from "../router";

const PAGE = 20;
const STATUSES = ["received", "processing", "awaiting_review", "approved", "rejected", "clarification_sent", "failed"];

export default function HistoryPage() {
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<RequestList | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await listRequests(status || null, PAGE, offset));
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load the history.");
    }
  }, [status, offset]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load]);

  const total = data?.total ?? 0;
  return (
    <div className="space-y-3">
      <div className="flex items-end gap-3">
        <h1 className="text-xl font-semibold">History</h1>
        <div className="ml-auto">
          <label htmlFor="status" className="mr-2 text-sm text-slate-600">
            Status
          </label>
          <select
            id="status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setOffset(0);
            }}
            className="rounded border border-slate-300 bg-white px-2 py-1 text-sm"
          >
            <option value="">All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {statusLabel(s)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {error && <Banner tone="error">{error}</Banner>}
      <div className="overflow-auto rounded-lg border border-slate-200 bg-white shadow-sm">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="text-xs text-slate-600">
              {["Run", "Status", "Category", "Source", "Rows", "Flags", "Reviewer", "Updated", ""].map((h) => (
                <th key={h} className="sticky top-0 border-b border-slate-200 bg-slate-50 px-3 py-2 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data?.items.map((r) => (
              <tr key={r.run_id} className="hover:bg-slate-50">
                <td className="border-b border-slate-100 px-3 py-1.5 font-mono text-xs">
                  <a className="text-blue-700 underline" href={hrefs.run(r.run_id)}>
                    {r.run_id}
                  </a>
                </td>
                <td className="border-b border-slate-100 px-3 py-1.5">
                  <StatusBadge status={r.status} />
                </td>
                <td className="border-b border-slate-100 px-3 py-1.5">{r.category ?? "—"}</td>
                <td className="max-w-[12rem] truncate border-b border-slate-100 px-3 py-1.5">{r.source_name ?? "pasted"}</td>
                <td className="border-b border-slate-100 px-3 py-1.5 tabular-nums">{r.row_count}</td>
                <td className="border-b border-slate-100 px-3 py-1.5 tabular-nums">{r.flag_count}</td>
                <td className="border-b border-slate-100 px-3 py-1.5">{r.reviewer ?? "—"}</td>
                <td className="border-b border-slate-100 px-3 py-1.5 text-xs tabular-nums">{new Date(r.updated_at).toLocaleString()}</td>
                <td className="border-b border-slate-100 px-3 py-1.5 text-xs">
                  {r.status === "approved" && (
                    <a className="text-blue-700 underline" href={packageUrl(r.run_id)} download>
                      Package
                    </a>
                  )}
                </td>
              </tr>
            ))}
            {data && data.items.length === 0 && (
              <tr>
                <td colSpan={9} className="px-3 py-6 text-center text-slate-500">
                  No requests yet. <a className="text-blue-700 underline" href={hrefs.new}>Submit one</a>.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-3 text-sm text-slate-600">
        <span className="tabular-nums">
          {total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE, total)} of {total}
        </span>
        <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="rounded border border-slate-300 px-2 py-1 disabled:opacity-50">
          Previous
        </button>
        <button type="button" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)} className="rounded border border-slate-300 px-2 py-1 disabled:opacity-50">
          Next
        </button>
      </div>
    </div>
  );
}
