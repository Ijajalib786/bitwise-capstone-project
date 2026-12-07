import { useEffect, useMemo, useState } from "react";

import { ApiError, getConfig, getTemplates, review } from "../api/client";
import {
  ACTIVE,
  type DecisionBody,
  type FieldEdit,
  type FullDetail,
  type ParamValue,
  type Template,
} from "../api/types";
import Banner from "../components/Banner";
import CheckResults from "../components/CheckResults";
import ClarificationPanel from "../components/ClarificationPanel";
import DecisionBar from "../components/DecisionBar";
import DecisionHistory from "../components/DecisionHistory";
import EmailPanel from "../components/EmailPanel";
import EventLog from "../components/EventLog";
import FieldTable, { editKey } from "../components/FieldTable";
import FlagList from "../components/FlagList";
import ImageViewer from "../components/ImageViewer";
import PackageLinks from "../components/PackageLinks";
import Section from "../components/Section";
import SqlDiff from "../components/SqlDiff";
import SqlViewer from "../components/SqlViewer";
import StatusBadge from "../components/StatusBadge";
import { useReviewerName, usePreviousSql, useRun } from "../hooks";
import { hrefs } from "../router";

export default function RunPage({ id }: { id: string }) {
  const run = useRun(id);
  const { detail } = run;
  const full = detail && !detail.queued ? detail : null;
  const previousSql = usePreviousSql(id, full?.sql);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [threshold, setThreshold] = useState(0.8);

  useEffect(() => {
    getTemplates().then(setTemplates).catch(() => undefined);
    getConfig().then((c) => setThreshold(c.confidence_threshold)).catch(() => undefined);
  }, []);

  const status = detail?.status;
  const active = status ? ACTIVE.includes(status) : false;
  const template = templates.find((t) => t.name === (full?.classification?.category ?? full?.request.category));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <a href={hrefs.history} className="text-sm text-blue-700 underline">
          ← History
        </a>
        <h1 className="font-mono text-lg font-semibold">{id}</h1>
        {status && <StatusBadge status={status} />}
        {full?.classification && (
          <span className="text-sm text-slate-600">
            {template?.title ?? full.classification.category} · confidence{" "}
            <span className="tabular-nums">{full.classification.confidence.toFixed(2)}</span>
          </span>
        )}
        {detail?.request.source_name && <span className="text-sm text-slate-500">{detail.request.source_name}</span>}
      </div>

      {run.error && (
        <Banner tone="error">
          {run.error}{" "}
          <button type="button" className="underline" onClick={() => void run.refresh()}>
            Retry
          </button>
        </Banner>
      )}
      {run.loading && !detail && <p className="text-sm text-slate-600">Loading…</p>}

      {detail && (detail.queued || active) && (
        <Section title="Working on it">
          <p className="mb-2 text-sm text-slate-600">
            The email is being read and the script is being built and tried in the sandbox. This page updates by itself.
          </p>
          <EventLog events={run.events} busy />
        </Section>
      )}

      {full && full.status === "awaiting_review" && (
        <ReviewView full={full} run={run} templates={templates} template={template} threshold={threshold} previousSql={previousSql} />
      )}

      {full && full.status === "approved" && (
        <>
          <Banner tone="success">Approved. The package is ready to download.</Banner>
          <Section title="Package">{full.package_ready ? <PackageLinks runId={id} /> : <p className="text-sm">The package files are not available.</p>}</Section>
          <Details full={full} template={template} threshold={threshold} />
        </>
      )}

      {full && full.status === "clarification_sent" && (
        <>
          <Banner tone="info">A clarification was requested. No script was produced for this request.</Banner>
          {full.clarification_draft ? (
            <Section title="Drafted email to the sender">
              <ClarificationPanel draft={full.clarification_draft} />
            </Section>
          ) : (
            <Banner tone="warning">No draft is available.</Banner>
          )}
        </>
      )}

      {full && full.status === "rejected" && <Banner tone="warning">This request was rejected. No script was released.</Banner>}
      {full && full.status === "failed" && <Banner tone="error">This run failed: {full.error ?? "an unknown error occurred."}</Banner>}

      {full && full.status !== "awaiting_review" && full.status !== "approved" && full.classification?.category !== "unknown" && full.sql && (
        <Details full={full} template={template} threshold={threshold} />
      )}

      {full && (
        <>
          <Section title="Decisions">
            <DecisionHistory decisions={full.decisions} />
          </Section>
          {full.status !== "processing" && (
            <Section title="Step log">
              <EventLog events={run.events} />
            </Section>
          )}
        </>
      )}
    </div>
  );
}

function Details({ full, template, threshold }: { full: FullDetail; template: Template | undefined; threshold: number }) {
  const [image, setImage] = useState<number | null>(null);
  return (
    <>
      <Section title="Extracted values">
        <FieldTable extraction={full.extraction} template={template} pending={{}} editable={false} threshold={threshold} onEdit={() => undefined} onOpenImage={setImage} />
        {full.images.length > 0 && (
          <div className="mt-3">
            <ImageViewer runId={full.run_id} images={full.images} selected={image} onSelect={setImage} />
          </div>
        )}
      </Section>
      <Section title="Script">
        <SqlViewer sql={full.sql} problems={full.build_problems} />
      </Section>
      <Section title="Checks">
        <CheckResults report={full.static_report} sandbox={full.sandbox_report} />
      </Section>
    </>
  );
}

function toValue(original: ParamValue | null | undefined, text: string): ParamValue {
  const trimmed = text.trim();
  return typeof original === "number" && /^-?\d+$/.test(trimmed) ? Number(trimmed) : trimmed;
}

function ReviewView({
  full,
  run,
  templates,
  template,
  threshold,
  previousSql,
}: {
  full: FullDetail;
  run: ReturnType<typeof useRun>;
  templates: Template[];
  template: Template | undefined;
  threshold: number;
  previousSql: string | null;
}) {
  const [reviewer, setReviewer] = useReviewerName();
  const [pending, setPending] = useState<Record<string, string>>({});
  const [image, setImage] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  // A new extraction (after an edit was applied) replaces any typed-but-unsent values
  const extractionKey = useMemo(() => JSON.stringify(full.extraction), [full.extraction]);
  useEffect(() => setPending({}), [extractionKey]);

  const original = (record: number | null, field: string): ParamValue | null | undefined =>
    record === null ? full.extraction.shared[field]?.value : full.extraction.records[record]?.[field]?.value;

  const changes: FieldEdit[] = Object.entries(pending).flatMap(([key, text]) => {
    const [r, ...rest] = key.split(":");
    const field = rest.join(":");
    const record = r === "s" ? null : Number(r);
    const before = original(record, field);
    if ((before == null ? "" : String(before)) === text.trim()) return [];
    if (text.trim() === "") return []; // a value cannot be cleared; reject the row instead
    return [{ record, field, value: toValue(before, text) }];
  });

  function onEdit(record: number | null, field: string, value: string) {
    setPending((old) => ({ ...old, [editKey(record, field)]: value }));
  }

  async function decide(body: DecisionBody) {
    setBusy(true);
    setProblem(null);
    try {
      run.accept(await review(full.run_id, body));
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "The decision could not be sent.");
      await run.refresh();
    } finally {
      setBusy(false);
    }
  }
  const name = reviewer.trim();
  const showDiff = previousSql !== null && full.sql !== null && previousSql !== full.sql;

  return (
    <div className="space-y-4">
      {problem && <Banner tone="error">{problem}</Banner>}
      {full.flags.length > 0 && (
        <Banner tone="warning">
          {full.flags.length} flag(s) need your attention before you decide.
        </Banner>
      )}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div className="space-y-4">
          <Section title="Email">
            <EmailPanel email={full.email} skipped={full.skipped} warnings={full.parse_warnings} />
          </Section>
          <Section title={`Images (${full.images.length})`}>
            <ImageViewer runId={full.run_id} images={full.images} selected={image} onSelect={setImage} />
          </Section>
        </div>
        <div className="space-y-4">
          <Section title={`Flags (${full.flags.length})`}>
            <FlagList flags={full.flags} />
          </Section>
          <Section
            title="Extracted values"
            aside={<span className="text-xs text-slate-500">Edit a value, then “Apply edits” to regenerate the script.</span>}
          >
            <FieldTable
              extraction={full.extraction}
              template={template ?? templates[0]}
              pending={pending}
              editable={!busy}
              threshold={threshold}
              onEdit={onEdit}
              onOpenImage={setImage}
            />
          </Section>
          <Section title="Script">
            <SqlViewer sql={full.sql} problems={full.build_problems} />
          </Section>
          {showDiff && (
            <Section title="What changed in the script">
              <SqlDiff before={previousSql} after={full.sql ?? ""} />
            </Section>
          )}
          <Section title="Checks">
            <CheckResults report={full.static_report} sandbox={full.sandbox_report} />
          </Section>
        </div>
      </div>
      <DecisionBar
        detail={full}
        reviewer={reviewer}
        onReviewer={setReviewer}
        pendingCount={changes.length}
        busy={busy}
        onApprove={() => void decide({ decision: "approve", reviewer: name })}
        onApplyEdits={() => void decide({ decision: "edit", reviewer: name, edits: changes })}
        onDiscard={() => setPending({})}
        onReject={(reason) => void decide({ decision: "reject", reviewer: name, reason })}
        onClarify={(note) => void decide({ decision: "clarify", reviewer: name, note })}
      />
    </div>
  );
}
