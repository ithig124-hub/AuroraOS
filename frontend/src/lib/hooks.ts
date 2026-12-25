import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

export function useApi<T>(
  path: string | null,
  options: { poll?: number; enabled?: boolean } = {},
) {
  const { poll, enabled = true } = options;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(Boolean(path) && enabled);
  const mounted = useRef(true);
  const inFlight = useRef<AbortController | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      inFlight.current?.abort();
    };
  }, []);

  const load = useCallback(
    async (quiet = false) => {
      if (!path || !enabled) return;
      // Background polling must never abort a slow first request; wait for it.
      if (quiet && inFlight.current) return;
      inFlight.current?.abort();
      const controller = new AbortController();
      inFlight.current = controller;
      if (!quiet) setLoading(true);
      try {
        const result = await api<T>(path, { signal: controller.signal });
        if (mounted.current && !controller.signal.aborted) {
          setData(result);
          setError(null);
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        if (mounted.current) setError(err instanceof ApiError ? err : new ApiError(0, "error", String(err)));
      } finally {
        if (inFlight.current === controller) inFlight.current = null;
        if (mounted.current && !controller.signal.aborted) setLoading(false);
      }
    },
    [path, enabled],
  );

  useEffect(() => {
    setData(null);
    setError(null);
    if (!path || !enabled) {
      setLoading(false);
      return;
    }
    void load();
  }, [load, path, enabled]);

  useEffect(() => {
    if (!poll || !path || !enabled) return;
    const timer = window.setInterval(() => void load(true), poll);
    return () => window.clearInterval(timer);
  }, [poll, path, enabled, load]);

  return { data, error, loading, reload: load, setData };
}

export type AsyncState = "idle" | "working" | "done" | "error";

export function useBusy() {
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async (key: string, task: () => Promise<unknown>) => {
    setBusy(key);
    try {
      return await task();
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, run };
}

export function useUptime() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}
