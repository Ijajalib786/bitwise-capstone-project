import { useEffect, useState } from "react";

export type Route =
  | { name: "new" }
  | { name: "history" }
  | { name: "templates" }
  | { name: "run"; id: string }
  | { name: "missing" };

const RUN_ID = /^[A-Za-z0-9_-]{1,64}$/;

export function parseHash(hash: string): Route {
  const path = hash.replace(/^#\/?/, "").split("?")[0];
  const parts = path.split("/").filter(Boolean);
  if (parts.length === 0 || parts[0] === "new") return { name: "new" };
  if (parts[0] === "requests" && parts.length === 1) return { name: "history" };
  if (parts[0] === "requests" && parts.length === 2 && RUN_ID.test(parts[1])) {
    return { name: "run", id: parts[1] };
  }
  if (parts[0] === "templates" && parts.length === 1) return { name: "templates" };
  return { name: "missing" };
}

export const hrefs = {
  new: "#/new",
  history: "#/requests",
  templates: "#/templates",
  run: (id: string) => `#/requests/${id}`,
};

export function go(href: string) {
  window.location.hash = href;
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
