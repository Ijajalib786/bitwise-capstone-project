import type {
  AppConfig,
  DecisionBody,
  RequestList,
  RunDetail,
  Template,
} from "./types";

/** An error with a message that is safe to show. */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    throw new ApiError(0, "The API is unreachable. Is it running on port 8000?");
  }
  if (!response.ok) {
    let message = `The request failed (HTTP ${response.status}).`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (response.status === 422) message = "Some of the input was not valid.";
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(response.status, message);
  }
  return response.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const fetchHealth = (signal?: AbortSignal) =>
  request<{ status: string }>("/api/health", { signal });

export const getConfig = () => request<AppConfig>("/api/config");

export const putConfig = (update: { confidence_threshold?: number; teams_enabled?: boolean }) =>
  request<AppConfig>("/api/config", json("PUT", update));

export const getTemplates = () => request<Template[]>("/api/templates");

export function listRequests(status: string | null, limit: number, offset: number) {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (status) query.set("status", status);
  return request<RequestList>(`/api/requests?${query}`);
}

export const getRun = (id: string, signal?: AbortSignal) =>
  request<RunDetail>(`/api/requests/${encodeURIComponent(id)}`, { signal });

/** Only fields that have a value are sent. */
export function submitFile(file: File, category: string) {
  const form = new FormData();
  form.append("file", file);
  if (category) form.append("category", category);
  return request<{ run_id: string }>("/api/requests", { method: "POST", body: form });
}

export function submitPasted(text: string, images: File[], category: string) {
  const form = new FormData();
  form.append("text", text);
  for (const image of images) form.append("images", image);
  if (category) form.append("category", category);
  return request<{ run_id: string }>("/api/requests", { method: "POST", body: form });
}

export const review = (id: string, body: DecisionBody) =>
  request<RunDetail>(`/api/requests/${encodeURIComponent(id)}/review`, json("POST", body));

export const imageUrl = (id: string, n: number) =>
  `/api/requests/${encodeURIComponent(id)}/images/${n}`;

export const packageUrl = (id: string, part: "" | "sql" | "report" = "") =>
  `/api/requests/${encodeURIComponent(id)}/package${part ? `/${part}` : ""}`;
