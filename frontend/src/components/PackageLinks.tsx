import { packageUrl } from "../api/client";

export default function PackageLinks({ runId }: { runId: string }) {
  const link = "rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-100";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        <a className={`${link} bg-blue-600 text-white hover:bg-blue-700`} href={packageUrl(runId)} download>
          Download package (.zip)
        </a>
        <a className={link} href={packageUrl(runId, "sql")} download>
          Script (.sql)
        </a>
        <a className={link} href={packageUrl(runId, "report")} download>
          Execution report (.json)
        </a>
      </div>
      <p className="text-xs text-slate-600">
        The script ends in ROLLBACK. A person runs it through their own process and changes ROLLBACK to COMMIT
        deliberately; ScriptSmith never runs it on a real database.
      </p>
    </div>
  );
}
