import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, getRun } from "./api/client";
import { streamEvents } from "./api/events";
import { ACTIVE, type RunDetail, type Status, type StepEvent } from "./api/types";

const NAME_KEY = "scriptsmith.reviewer";

/** The reviewer's typed name, remembered in this browser. */
export function useReviewerName(): [string, (name: string) => void] {
  const [name, setName] = useState(() => localStorage.getItem(NAME_KEY) ?? "");
  const update = useCallback((value: string) => {
    setName(value);
    localStorage.setItem(NAME_KEY, value);
  }, []);
  return [name, update];
}

export interface RunState {
  detail: RunDetail | null;
  events: StepEvent[];
  error: string | null;
  loading: boolean;
  /** Accept a fresh detail (for example the answer to a decision) and load the new events. */
  accept: (detail: RunDetail) => void;
  refresh: () => Promise<void>;
}

/**
 * One run: its detail, and its step log. While the run is working the log follows the live
 * stream; otherwise it is loaded once and again after each decision.
 */
export function useRun(id: string): RunState {
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<StepEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const lastSeq = useRef(0);
  const status = useRef<Status | null>(null);
  const alive = useRef(true);
  const streaming = useRef<AbortController | null>(null);

  const addEvent = useCallback((event: StepEvent) => {
    if (event.seq <= lastSeq.current) return; // de-duplicate on reconnect
    lastSeq.current = event.seq;
    setEvents((old) => [...old, event]);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await getRun(id);
      if (!alive.current) return;
      status.current = next.status;
      setDetail(next);
      setError(null);
    } catch (e) {
      if (alive.current) setError(e instanceof ApiError ? e.message : "Could not load the run.");
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [id]);

  /** Read the stored events after the last one seen, and keep following while the run is active. */
  const follow = useCallback(() => {
    streaming.current?.abort();
    const controller = new AbortController();
    streaming.current = controller;
    void (async () => {
      let first = true;
      while (!controller.signal.aborted) {
        const active = status.current === null || ACTIVE.includes(status.current);
        try {
          await streamEvents(
            id,
            lastSeq.current,
            active,
            (message) => {
              if (message.kind === "step") addEvent(message.event);
              else if (message.status !== status.current) void refresh();
            },
            controller.signal,
          );
        } catch (e) {
          if (controller.signal.aborted) return;
          if (first && e instanceof Error && /404/.test(e.message)) return;
        }
        first = false;
        const stillActive = status.current === null || ACTIVE.includes(status.current);
        if (!stillActive) return;
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (!controller.signal.aborted) await refresh();
      }
    })();
  }, [addEvent, id, refresh]);

  useEffect(() => {
    alive.current = true;
    lastSeq.current = 0;
    status.current = null;
    setDetail(null);
    setEvents([]);
    setError(null);
    setLoading(true);
    void refresh().then(() => {
      if (alive.current) follow();
    });
    return () => {
      alive.current = false;
      streaming.current?.abort();
    };
  }, [id, refresh, follow]);

  const accept = useCallback(
    (next: RunDetail) => {
      status.current = next.status;
      setDetail(next);
      setError(null);
      follow(); // loads the events the decision added
    },
    [follow],
  );

  return { detail, events, error, loading, accept, refresh };
}

/** The SQL as it was before the latest change, kept for this browser session only. */
export function usePreviousSql(runId: string, sql: string | null | undefined): string | null {
  const key = `scriptsmith.sql.${runId}`;
  const [previous, setPrevious] = useState<string | null>(null);
  useEffect(() => {
    if (!sql) return;
    let saved: { previous: string | null; current: string } | null = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(key) ?? "null");
    } catch {
      saved = null;
    }
    let next = saved;
    if (!saved) next = { previous: null, current: sql };
    else if (saved.current !== sql) next = { previous: saved.current, current: sql };
    if (next) {
      sessionStorage.setItem(key, JSON.stringify(next));
      setPrevious(next.previous);
    }
  }, [key, sql]);
  return previous;
}
