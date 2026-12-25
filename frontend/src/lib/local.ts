/** Small helpers for the data that belongs to one browser, not to the server.

 * Calculator history, calendar notes and clipboard entries are things a person
 * typed into this browser. They are kept in localStorage rather than in
 * SQLite, which also means a private window simply forgets them.
 */

import { useCallback, useState } from "react";

export function readLocal<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeLocal(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode or a full quota: the page keeps its in-memory copy */
  }
}

export function useLocalState<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => readLocal(key, initial));
  const update = useCallback(
    (next: T | ((current: T) => T)) => {
      setValue((current) => {
        const resolved = typeof next === "function" ? (next as (current: T) => T)(current) : next;
        writeLocal(key, resolved);
        return resolved;
      });
    },
    [key],
  );
  return [value, update] as const;
}
