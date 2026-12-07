import { useEffect, useState } from "react";

import { ApiError, getConfig, getTemplates, putConfig } from "../api/client";
import type { AppConfig, FieldDef, Template } from "../api/types";
import Banner from "../components/Banner";
import Section from "../components/Section";

function Fields({ title, fields }: { title: string; fields: FieldDef[] }) {
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      <div className="overflow-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="text-slate-600">
              {["Field", "Type", "Role", "Column", "Required", "Allowed values / pattern"].map((h) => (
                <th key={h} className="border-b border-slate-200 bg-slate-50 px-2 py-1 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {fields.map((f) => (
              <tr key={f.name}>
                <td className="border-b border-slate-100 px-2 py-1 font-mono">{f.name}</td>
                <td className="border-b border-slate-100 px-2 py-1">{f.type}</td>
                <td className="border-b border-slate-100 px-2 py-1">{f.role}</td>
                <td className="border-b border-slate-100 px-2 py-1 font-mono">{f.column}</td>
                <td className="border-b border-slate-100 px-2 py-1">{f.required ? "yes" : "no"}</td>
                <td className="border-b border-slate-100 px-2 py-1 font-mono">{f.values?.join(", ") ?? f.pattern ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Settings() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [value, setValue] = useState(0.8);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    getConfig()
      .then((c) => {
        setConfig(c);
        setValue(c.confidence_threshold);
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the settings."));
  }, []);

  async function update(change: { confidence_threshold?: number; teams_enabled?: boolean }) {
    setError(null);
    setSaved(false);
    try {
      const next = await putConfig(change);
      setConfig(next);
      setValue(next.confidence_threshold);
      setSaved(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The setting could not be saved.");
    }
  }

  if (!config) return error ? <Banner tone="error">{error}</Banner> : <p className="text-sm text-slate-600">Loading…</p>;
  return (
    <div className="space-y-3 text-sm">
      {error && <Banner tone="error">{error}</Banner>}
      <div>
        <label htmlFor="threshold" className="block font-medium">
          Confidence threshold: <span className="tabular-nums">{value.toFixed(2)}</span>
        </label>
        <div className="flex items-center gap-3">
          <input
            id="threshold"
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={value}
            onChange={(e) => setValue(Number(e.target.value))}
            className="w-64"
          />
          <button
            type="button"
            onClick={() => void update({ confidence_threshold: value })}
            disabled={value === config.confidence_threshold}
            className="rounded bg-blue-600 px-3 py-1 text-white disabled:opacity-50"
          >
            Save
          </button>
          {saved && <span className="text-green-800">Saved. Applies to new runs.</span>}
        </div>
        <p className="text-xs text-slate-500">Values below this are flagged for the reviewer.</p>
      </div>
      <div>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={config.teams.enabled}
            disabled={!config.teams.configured}
            onChange={(e) => void update({ teams_enabled: e.target.checked })}
          />
          Send Teams notifications
        </label>
        {!config.teams.configured && (
          <p className="text-xs text-slate-500">No Teams webhook is set in config/.env, so this is unavailable.</p>
        )}
      </div>
      <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-0.5 text-xs text-slate-700">
        <dt className="text-slate-500">Claude</dt>
        <dd>{config.claude_configured ? `configured (${config.model})` : "not configured"}</dd>
        <dt className="text-slate-500">Langfuse tracing</dt>
        <dd>{config.langfuse.enabled ? `on (content ${config.langfuse.capture_content ? "included" : "not included"})` : "off"}</dd>
        <dt className="text-slate-500">Upload limits</dt>
        <dd>
          {config.limits.max_upload_mb} MB per file, {config.limits.max_upload_images} images
        </dd>
        <dt className="text-slate-500">Run files</dt>
        <dd className="font-mono">{config.folders.runs}</dd>
        <dt className="text-slate-500">Audit database</dt>
        <dd className="font-mono">{config.folders.database}</dd>
      </dl>
    </div>
  );
}

export default function TemplatesPage() {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    getTemplates()
      .then(setTemplates)
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the templates."));
  }, []);
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Templates and settings</h1>
      {error && <Banner tone="error">{error}</Banner>}
      {templates?.map((t) => (
        <Section key={t.name} title={t.title} aside={<span className="font-mono text-xs text-slate-500">{t.name}</span>}>
          <div className="space-y-3">
            <p className="text-sm text-slate-700">{t.description}</p>
            <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-0.5 text-sm">
              <dt className="text-slate-500">Target table</dt>
              <dd className="font-mono">{t.target_table}</dd>
              <dt className="text-slate-500">Approved tables</dt>
              <dd className="font-mono">{t.approved_tables.join(", ")}</dd>
              <dt className="text-slate-500">Expected rows</dt>
              <dd>{t.expected_rows === "record_count" ? "one per listed record" : t.expected_rows}</dd>
              <dt className="text-slate-500">SQL template</dt>
              <dd>{t.has_sql_template ? "✓ present" : "✕ missing"}</dd>
            </dl>
            <Fields title="Per-row fields" fields={t.record_fields} />
            <Fields title="Shared fields" fields={t.shared_fields} />
          </div>
        </Section>
      ))}
      <Section title="Settings">
        <Settings />
      </Section>
    </div>
  );
}
