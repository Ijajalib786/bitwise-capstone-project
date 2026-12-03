import { useEffect, useState } from "react";

import { fetchHealth } from "./api/client";

type BackendState = "checking" | "ok" | "unreachable";

const styles: Record<BackendState, string> = {
  checking: "bg-slate-100 text-slate-700",
  ok: "bg-green-100 text-green-800",
  unreachable: "bg-red-100 text-red-800",
};

const labels: Record<BackendState, string> = {
  checking: "Checking backend…",
  ok: "Backend OK",
  unreachable: "Backend unreachable",
};

export default function App() {
  const [backend, setBackend] = useState<BackendState>("checking");

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((health) => setBackend(health.status === "ok" ? "ok" : "unreachable"))
      .catch(() => {
        if (!controller.signal.aborted) setBackend("unreachable");
      });
    return () => controller.abort();
  }, []);

  return (
    <main className="mx-auto max-w-2xl p-8">
      <h1 className="text-2xl font-semibold text-slate-900">ScriptSmith</h1>
      <p className="mt-2 text-slate-600">
        Human-supervised data-correction scripts from operations emails.
      </p>
      <p
        role="status"
        className={`mt-6 inline-block rounded-md px-3 py-1 text-sm font-medium ${styles[backend]}`}
      >
        {labels[backend]}
      </p>
    </main>
  );
}
