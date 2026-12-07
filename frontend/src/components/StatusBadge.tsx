import type { Status } from "../api/types";

const LOOK: Record<Status, { label: string; icon: string; classes: string }> = {
  received: { label: "Queued", icon: "…", classes: "bg-slate-100 text-slate-700" },
  processing: { label: "Processing", icon: "⟳", classes: "bg-blue-100 text-blue-800" },
  awaiting_review: { label: "Awaiting review", icon: "●", classes: "bg-amber-100 text-amber-900" },
  approved: { label: "Approved", icon: "✓", classes: "bg-green-100 text-green-800" },
  rejected: { label: "Rejected", icon: "✕", classes: "bg-red-100 text-red-800" },
  clarification_sent: { label: "Clarification drafted", icon: "✉", classes: "bg-violet-100 text-violet-800" },
  failed: { label: "Failed", icon: "!", classes: "bg-red-100 text-red-800" },
};

export function statusLabel(status: string): string {
  return LOOK[status as Status]?.label ?? status;
}

export default function StatusBadge({ status }: { status: string }) {
  const look = LOOK[status as Status] ?? { label: status, icon: "?", classes: "bg-slate-100 text-slate-700" };
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ${look.classes}`}>
      <span aria-hidden="true">{look.icon}</span>
      {look.label}
    </span>
  );
}
