import { useEffect, useRef } from "react";

import type { StepEvent } from "../api/types";

const LEVEL: Record<string, string> = {
  info: "text-slate-700",
  warning: "text-amber-700",
  error: "text-red-700",
};

export default function EventLog({ events, busy }: { events: StepEvent[]; busy?: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [events.length]);
  return (
    <div className="max-h-72 overflow-auto rounded-md bg-slate-50 p-2 font-mono text-xs" aria-live="polite">
      {events.length === 0 && <p className="text-slate-500">{busy ? "Waiting for the first step…" : "No steps recorded."}</p>}
      {events.map((e) => (
        <div key={e.seq} className={`flex flex-col gap-0.5 py-0.5 sm:flex-row sm:gap-2 ${LEVEL[e.level] ?? LEVEL.info}`}>
          <span className="shrink-0 text-slate-400 tabular-nums">{new Date(e.ts).toLocaleTimeString()}</span>
          <span className="sm:w-32 shrink-0 font-semibold">{e.node}</span>
          <span className="min-w-0 whitespace-pre-wrap break-words">
            {e.level !== "info" && <b>[{e.level}] </b>}
            {e.message}
          </span>
        </div>
      ))}
      {busy && <p className="animate-pulse pt-1 text-slate-500">Working…</p>}
      <div ref={end} />
    </div>
  );
}
