import { useEffect, useState, type ReactNode } from "react";

import { fetchHealth } from "../api/client";
import { hrefs, type Route } from "../router";

type Backend = "checking" | "ok" | "unreachable";

const NAV: { name: Route["name"]; label: string; href: string }[] = [
  { name: "new", label: "New request", href: hrefs.new },
  { name: "history", label: "History", href: hrefs.history },
  { name: "templates", label: "Templates", href: hrefs.templates },
];

export default function AppShell({ route, children }: { route: Route; children: ReactNode }) {
  const [backend, setBackend] = useState<Backend>("checking");
  useEffect(() => {
    const controller = new AbortController();
    const check = () =>
      fetchHealth(controller.signal)
        .then((h) => setBackend(h.status === "ok" ? "ok" : "unreachable"))
        .catch(() => {
          if (!controller.signal.aborted) setBackend("unreachable");
        });
    void check();
    const timer = setInterval(check, 15000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);
  const dot = { checking: "bg-slate-400", ok: "bg-green-500", unreachable: "bg-red-500" }[backend];
  const active = route.name === "run" ? "history" : route.name;
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center gap-6 px-4 py-2">
          <a href={hrefs.new} className="text-lg font-semibold text-slate-900">
            ScriptSmith
          </a>
          <nav className="flex gap-1" aria-label="Main">
            {NAV.map((item) => (
              <a
                key={item.name}
                href={item.href}
                aria-current={active === item.name ? "page" : undefined}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  active === item.name ? "bg-blue-50 text-blue-800" : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {item.label}
              </a>
            ))}
          </nav>
          <p role="status" className="ml-auto flex items-center gap-2 text-xs text-slate-600">
            <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden="true" />
            {backend === "ok" ? "API connected" : backend === "checking" ? "Checking API…" : "API unreachable"}
          </p>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-5">{children}</main>
    </div>
  );
}
