import { useEffect, useState, type FormEvent } from "react";

import { ApiError, getConfig, getTemplates, submitFile, submitPasted } from "../api/client";
import type { AppConfig, Template } from "../api/types";
import Banner from "../components/Banner";
import Section from "../components/Section";
import { go, hrefs } from "../router";

type Mode = "file" | "pasted";

export default function IntakePage() {
  const [mode, setMode] = useState<Mode>("file");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [images, setImages] = useState<File[]>([]);
  const [category, setCategory] = useState("");
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getConfig().then(setConfig).catch(() => undefined);
    getTemplates().then(setTemplates).catch(() => undefined);
  }, []);

  const maxMb = config?.limits.max_upload_mb;
  const maxImages = config?.limits.max_upload_images;
  const ready = mode === "file" ? file !== null : text.trim().length > 0;

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!ready || busy) return;
    setError(null);
    if (mode === "file" && file && maxMb && file.size > maxMb * 1024 * 1024) {
      setError(`The file is larger than ${maxMb} MB.`);
      return;
    }
    if (mode === "pasted" && maxImages !== undefined && images.length > maxImages) {
      setError(`At most ${maxImages} images are allowed.`);
      return;
    }
    setBusy(true);
    try {
      const result =
        mode === "file" && file
          ? await submitFile(file, category)
          : await submitPasted(text, images, category);
      go(hrefs.run(result.run_id));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The request could not be sent.");
      setBusy(false);
    }
  }

  const tab = (value: Mode, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={mode === value}
      onClick={() => setMode(value)}
      className={`rounded-md px-3 py-1.5 text-sm font-medium ${
        mode === value ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
      }`}
    >
      {label}
    </button>
  );

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <h1 className="text-xl font-semibold">New request</h1>
      {config && !config.claude_configured && (
        <Banner tone="warning">
          Claude is not configured (ANTHROPIC_API_KEY is missing in config/.env), so submitting will be refused.
        </Banner>
      )}
      {error && <Banner tone="error">{error}</Banner>}
      <Section title="Submit an email">
        <form onSubmit={onSubmit} className="space-y-4">
          <div role="tablist" aria-label="Input type" className="flex gap-2">
            {tab("file", "Upload email file")}
            {tab("pasted", "Paste text and images")}
          </div>

          {mode === "file" ? (
            <div>
              <label htmlFor="file" className="block text-sm font-medium text-slate-700">
                Email file (.eml or .msg)
              </label>
              <input
                id="file"
                type="file"
                accept=".eml,.msg"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="mt-1 block w-full text-sm"
              />
              {maxMb && <p className="mt-1 text-xs text-slate-500">Up to {maxMb} MB.</p>}
            </div>
          ) : (
            <>
              <div>
                <label htmlFor="text" className="block text-sm font-medium text-slate-700">
                  Email text
                </label>
                <textarea
                  id="text"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  rows={8}
                  className="mt-1 block w-full rounded-md border border-slate-300 p-2 text-sm"
                  placeholder="Paste the body of the email here"
                />
              </div>
              <div>
                <label htmlFor="images" className="block text-sm font-medium text-slate-700">
                  Screenshots (PNG or JPEG, optional)
                </label>
                <input
                  id="images"
                  type="file"
                  accept="image/png,image/jpeg"
                  multiple
                  onChange={(e) => setImages(Array.from(e.target.files ?? []))}
                  className="mt-1 block w-full text-sm"
                />
                {maxImages !== undefined && (
                  <p className="mt-1 text-xs text-slate-500">
                    Up to {maxImages} images, {maxMb} MB each. {images.length} selected.
                  </p>
                )}
              </div>
            </>
          )}

          <div>
            <label htmlFor="category" className="block text-sm font-medium text-slate-700">
              Request type
            </label>
            <select
              id="category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="mt-1 block w-full rounded-md border border-slate-300 bg-white p-2 text-sm"
            >
              <option value="">Detect automatically</option>
              {templates.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.title}
                </option>
              ))}
            </select>
          </div>

          <button
            type="submit"
            disabled={!ready || busy}
            className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? "Sending…" : "Submit"}
          </button>
          <p className="text-xs text-slate-500">
            Submitting sends the email to Claude to read it. No SQL is run on any real database; the script is only
            tried in the sandbox and always rolled back.
          </p>
        </form>
      </Section>
    </div>
  );
}
