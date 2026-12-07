import type { Status, StepEvent } from "./types";

export type StreamMessage =
  | { kind: "step"; event: StepEvent }
  | { kind: "status"; status: Status };

/**
 * Reads the server-sent event stream with fetch (EventSource would reconnect forever after the
 * server closes a finished stream). Resolves when the stream ends or is aborted.
 * `follow=false` replays what is stored and ends.
 */
export async function streamEvents(
  runId: string,
  after: number,
  follow: boolean,
  onMessage: (message: StreamMessage) => void,
  signal: AbortSignal,
): Promise<void> {
  const url = `/api/requests/${encodeURIComponent(runId)}/events?after=${after}&follow=${follow}`;
  const response = await fetch(url, { signal, headers: { Accept: "text/event-stream" } });
  if (!response.ok || !response.body) throw new Error(`Event stream failed (${response.status}).`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const message = parseBlock(block);
      if (message) onMessage(message);
    }
  }
}

function parseBlock(block: string): StreamMessage | null {
  let name = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith(":")) continue; // keep-alive comment
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return null;
  try {
    const body = JSON.parse(data.join("\n"));
    if (name === "step") return { kind: "step", event: body as StepEvent };
    if (name === "status") return { kind: "status", status: body.status as Status };
  } catch {
    /* ignore a malformed block */
  }
  return null;
}
