import { useEffect } from "react";
import { Icon } from "./Icon";
import { api } from "../lib/api";
import type { PageId } from "./Shell";

export type MemoryGuardState = {
  level: "normal" | "tight" | "critical" | "disabled" | string;
  enabled: boolean;
  soft_pct: number;
  hard_pct: number;
  mem_pct: number | null;
  avail_mb: number | null;
  since: string | null;
  updated_at: string | null;
  available: boolean;
  heavy_panels: { page: string; label: string }[];
  log?: { ts: string; level: string; action: string; mem_pct: number | null; avail_mb: number | null; detail: string }[];
};

/** Pages that ask the browser for the most memory. */
export const HEAVY_PAGES: Record<string, string> = {
  vault: "Vault file browser",
  storage: "Storage manager",
  observatory: "Observatory",
  notebook: "Notebook",
  start: "Aether startpage",
  backups: "Backup Centre",
};

/**
 * Shown instead of a heavy panel while the memory guard says RAM is tight.
 * The panel's code stays unloaded; the guard logs that the panel was held.
 */
export function MemoryGuardNotice({
  page,
  state,
  onLoadAnyway,
  navigate,
}: {
  page: PageId;
  state: MemoryGuardState;
  onLoadAnyway?: () => void;
  navigate: (page: PageId) => void;
}) {
  const critical = state.level === "critical";
  const label = HEAVY_PAGES[page] ?? "This panel";

  useEffect(() => {
    void api("/system/memory-guard/deferred", { method: "POST", body: { page } }).catch(() => undefined);
  }, [page]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Memory guard</p>
          <h1>{label} is held for now</h1>
          <p className="page-lede">
            Aurora keeps heavy panels from loading while the 2 GB board is short of memory. Nothing was deleted and nothing
            was stopped.
          </p>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={() => navigate("home")}>
            <Icon name="home" size={14} /> Home
          </button>
        </div>
      </div>
      <div className={`glass panel stack memory-guard-card ${critical ? "critical" : "tight"}`}>
        <div className="row wrap" style={{ gap: 10, alignItems: "center" }}>
          <span className="room-icon"><Icon name="memory" size={20} /></span>
          <div className="grow">
            <strong>{critical ? "Memory is critically low" : "Memory is tight"}</strong>
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              {state.mem_pct !== null && state.mem_pct !== undefined ? `${Math.round(state.mem_pct)}% of RAM in use` : "RAM use is being read"}
              {state.avail_mb !== null && state.avail_mb !== undefined ? ` · ${Math.round(state.avail_mb)} MB available` : ""}.
              {" "}The guard lowers to normal below {Math.max(0, state.soft_pct - 4)}%.
            </p>
          </div>
          <span className={`badge ${critical ? "badge-danger" : "badge-warn"}`}>{state.level}</span>
        </div>
        <p className="small muted">
          {critical
            ? "Wait for memory to recover, then open this panel again. Lighter pages and the Sports tracker still work."
            : "You can load it once if you need it now. Other heavy panels stay unloaded."}
        </p>
        <div className="row wrap" style={{ gap: 8 }}>
          {!critical && onLoadAnyway ? (
            <button className="btn btn-primary btn-sm" onClick={onLoadAnyway}>
              Load anyway
            </button>
          ) : null}
          <button className="btn btn-sm" onClick={() => navigate("sporttracker")}>
            <Icon name="route" size={14} /> Sports tracker
          </button>
          <button className="btn btn-sm" onClick={() => navigate("focus")}>
            <Icon name="timer" size={14} /> Focus
          </button>
        </div>
        <p className="tiny faint">
          This hold was written to the memory guard log in Settings → Memory guard.
        </p>
      </div>
    </div>
  );
}
