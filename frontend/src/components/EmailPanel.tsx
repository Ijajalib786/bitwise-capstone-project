import type { EmailContent, Skipped } from "../api/types";

export default function EmailPanel({
  email,
  skipped,
  warnings,
}: {
  email: EmailContent | null;
  skipped: Skipped[];
  warnings: string[];
}) {
  if (!email) return <p className="text-sm text-slate-500">No email content.</p>;
  return (
    <div className="space-y-2 text-sm">
      <dl className="grid grid-cols-[5rem_1fr] gap-x-2 gap-y-0.5">
        <dt className="text-slate-500">Subject</dt>
        <dd className="font-medium break-words">{email.subject || "(none)"}</dd>
        <dt className="text-slate-500">From</dt>
        <dd className="break-words">{email.sender || "(unknown)"}</dd>
        {email.received_at && (
          <>
            <dt className="text-slate-500">Date</dt>
            <dd>{email.received_at}</dd>
          </>
        )}
        <dt className="text-slate-500">Format</dt>
        <dd>{email.format}</dd>
      </dl>
      {/* Email text is untrusted: shown as plain text only */}
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-50 p-2 font-sans text-sm">
        {email.body_text || "(empty body)"}
      </pre>
      {warnings.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-amber-800">
          {warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}
      {skipped.length > 0 && (
        <details className="text-xs text-slate-600">
          <summary className="cursor-pointer">{skipped.length} part(s) not used</summary>
          <ul className="mt-1 list-disc pl-5">
            {skipped.map((s, i) => (
              <li key={i}>
                {s.kind} {s.name && `"${s.name}"`}: {s.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
