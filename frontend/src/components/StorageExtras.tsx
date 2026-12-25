import { useState } from "react";
import { Icon } from "./Icon";
import { Badge, Callout, Empty, useToast } from "./ui";
import { api, ApiError, qs } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { DuplicateReport, Root, StorageGrowth } from "../lib/types";

/** A tiny line of the fullness history, so a trend is visible without a chart library. */
function Spark({ points }: { points: { used: number | null }[] }) {
  const values = points.map((point) => point.used).filter((value): value is number => value !== null);
  if (values.length < 2) return <span className="tiny faint">needs another day</span>;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const width = 120;
  const height = 26;
  const coords = values.map((value, index) => {
    const x = (index / (values.length - 1)) * width;
    const y = height - 3 - ((value - min) / span) * (height - 6);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" style={{ color: "var(--accent)" }}>
      <polyline points={coords.join(" ")} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/**
 * Fullness over time.
 *
 * The dashboard already says how full a disk is. This says what that number is
 * doing, which is the only way "94%" turns into a decision: "full in eleven
 * days" is actionable, "94% full" is not.
 */
export function GrowthPanel() {
  const toast = useToast();
  const growth = useApi<StorageGrowth>("/storage/growth?days=30", { poll: 60000 });
  const [busy, setBusy] = useState(false);

  async function recordNow() {
    setBusy(true);
    try {
      await api("/storage/growth/record", { method: "POST" });
      toast("success", "Reading recorded", "Today's fullness was measured for every location.");
      void growth.reload(true);
    } catch (err) {
      toast("error", "Reading not taken", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(false);
    }
  }

  const data = growth.data;

  return (
    <div className="glass panel">
      <div className="card-head">
        <div>
          <div className="label">Growth</div>
          <h2 style={{ marginTop: 4 }}>How fast the space is going</h2>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <Badge tone={data?.recorded_today ? "ok" : "neutral"}>
            {data?.recorded_today ? "recorded today" : "no reading today"}
          </Badge>
          <button className="btn btn-sm" onClick={() => void recordNow()} disabled={busy}>
            <Icon name="refresh" size={14} className={busy ? "spin" : ""} /> Record now
          </button>
        </div>
      </div>
      <p className="tiny faint">
        One reading a day per location, kept for {data?.max_days ?? 180} days. The projection is a straight line
        through the readings Aurora actually has — it is a warning, not a promise.
      </p>
      {growth.error ? <Callout tone="danger" title="Growth history is unavailable">{growth.error.message}</Callout> : null}
      {!data && growth.loading ? (
        <div className="empty"><Icon name="refresh" size={20} className="spin" /><span>Reading the history…</span></div>
      ) : null}
      {data && !data.roots.length ? (
        <Empty icon="layers" title="No readings yet">
          Aurora records fullness once an hour from now on, so the first trend appears tomorrow. Use “Record now” to
          take today's reading immediately.
        </Empty>
      ) : null}
      {data?.roots.length ? (
        <div className="list">
          {data.roots.map((item) => {
            const latest = item.latest;
            const percent =
              latest && latest.total && latest.used !== null ? (latest.used / latest.total) * 100 : null;
            return (
              <div className="list-item" key={item.root_id}>
                <span className="ico"><Icon name={item.root_id === "library" ? "vault" : "drive"} size={15} /></span>
                <div className="meta grow">
                  <strong style={{ fontWeight: 540 }}>{item.name}</strong>
                  <span>
                    {percent !== null
                      ? `${percent.toFixed(0)}% used · ${bytes(latest?.free ?? null)} free`
                      : "capacity unavailable"}
                    {item.per_day !== null && item.per_day !== 0
                      ? ` · ${item.per_day > 0 ? "+" : "−"}${bytes(Math.abs(item.per_day))}/day`
                      : ""}
                  </span>
                </div>
                <Spark points={item.points} />
                <span className="right" style={{ minWidth: 132, textAlign: "right" }}>
                  {item.days_until_full !== null ? (
                    <Badge tone={item.days_until_full < 30 ? "danger" : item.days_until_full < 90 ? "warn" : "info"}>
                      full in {item.days_until_full} day{item.days_until_full === 1 ? "" : "s"}
                    </Badge>
                  ) : (
                    <span className="tiny faint">{item.basis}</span>
                  )}
                  {item.full_on ? <span className="tiny faint" style={{ display: "block" }}>{item.full_on}</span> : null}
                </span>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Identical files, proven by full hash.
 *
 * Deleting a duplicate is the cheapest space anyone gets, but only if the
 * copies really are identical — so nothing is listed until two whole files
 * hash the same. Removal goes through the ordinary trash, which means a wrong
 * choice is recoverable like any other deleted file.
 */
export function DuplicatesPanel({ roots }: { roots: Root[] }) {
  const toast = useToast();
  const [rootId, setRootId] = useState("library");
  const [minBytes, setMinBytes] = useState(1024);
  const [report, setReport] = useState<DuplicateReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [chosen, setChosen] = useState<Set<string>>(new Set());

  async function scan() {
    setBusy(true);
    setError("");
    try {
      const result = await api<DuplicateReport>(
        `/files/duplicates${qs({ root_id: rootId, min_bytes: minBytes, limit: 50 })}`,
      );
      setReport(result);
      // Keep the first copy of each group and propose the rest: the least
      // destructive default, and one click away from doing nothing.
      const proposed = new Set<string>();
      for (const group of result.groups) {
        group.files.slice(1).forEach((file) => proposed.add(file.path));
      }
      setChosen(proposed);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(false);
    }
  }

  function toggle(path: string) {
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  async function trashSelected() {
    if (!chosen.size) return;
    setBusy(true);
    try {
      const result = await api<{ failed?: { path: string; error: string }[] }>("/files/delete", {
        method: "POST",
        body: { root_id: rootId, paths: [...chosen], permanent: false },
      });
      const failed = result.failed?.length ?? 0;
      toast(
        failed ? "error" : "success",
        `${chosen.size - failed} copies moved to the trash`,
        failed ? `${failed} could not be removed.` : "Empty the trash to reclaim the space.",
      );
      setChosen(new Set());
      await scan();
    } catch (err) {
      toast("error", "Not removed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="glass panel">
      <div className="card-head">
        <div>
          <div className="label">Space audit</div>
          <h2 style={{ marginTop: 4 }}>Duplicate files</h2>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <select
            value={rootId}
            onChange={(event) => { setRootId(event.target.value); setReport(null); setChosen(new Set()); }}
            aria-label="Location to scan for duplicates"
            style={{ width: "auto" }}
          >
            {(roots.length
              ? roots
              : [{ id: "library", name: "Aurora Library", path: "", kind: "library", read_only: false, note: "", capacity: null }]
            ).map((item) => (
              <option key={item.id} value={item.id}>{item.name}</option>
            ))}
          </select>
          <select
            value={minBytes}
            onChange={(event) => { setMinBytes(Number(event.target.value)); setReport(null); setChosen(new Set()); }}
            aria-label="Smallest file to compare"
            style={{ width: "auto" }}
          >
            <option value={1024}>from 1 KB</option>
            <option value={64 * 1024}>from 64 KB</option>
            <option value={1024 * 1024}>from 1 MB</option>
          </select>
          <button className="btn btn-sm" onClick={() => void scan()} disabled={busy}>
            <Icon name="search" size={14} className={busy ? "spin" : ""} />
            {report ? "Scan again" : "Find duplicates"}
          </button>
        </div>
      </div>
      <p className="tiny faint">
        Files of the same size are compared by their first 64 kB, then hashed in full — only identical bytes are
        reported. At most {report?.caps.files.toLocaleString() ?? "40,000"} files are examined and{" "}
        {report?.caps.hashes ?? 400} fully hashed per scan.
      </p>
      {error ? <Callout tone="danger" title="The scan did not finish">{error}</Callout> : null}
      {!report && !busy ? (
        <Empty icon="copy" title="Nothing scanned yet">
          Find identical files to reclaim space. Removal goes to the trash, so a wrong choice stays recoverable.
        </Empty>
      ) : null}
      {report ? (
        <>
          <div className="row wrap" style={{ gap: 8, margin: "4px 0 12px" }}>
            <Badge tone={report.count ? "warn" : "ok"}>
              {report.count} group{report.count === 1 ? "" : "s"}
            </Badge>
            <Badge tone="info">{bytes(report.potential_waste)} reclaimable</Badge>
            <Badge>{report.scanned.toLocaleString()} files examined</Badge>
            {report.truncated ? <Badge tone="warn">partial: a limit was reached</Badge> : null}
          </div>
          {!report.groups.length ? (
            <Empty icon="check" title="No duplicates found">
              Every file this scan compared is unique.{" "}
              {report.truncated ? "It stopped at a limit, so a larger location may still hold copies." : ""}
            </Empty>
          ) : (
            <div className="stack" style={{ gap: 12 }}>
              {report.groups.map((group) => (
                <div key={group.hash} className="stack" style={{ gap: 4 }}>
                  <div className="row wrap" style={{ gap: 8 }}>
                    <Badge tone="accent">{bytes(group.size)} each</Badge>
                    <span className="tiny faint">
                      {group.files.length} identical copies · {bytes(group.wasted)} wasted
                    </span>
                  </div>
                  {group.files.map((file) => (
                    <label key={file.path} className="check">
                      <input type="checkbox" checked={chosen.has(file.path)} onChange={() => toggle(file.path)} />
                      <span className="truncate" title={file.path}>
                        /{file.path}
                        {file.modified ? <span className="faint tiny"> · {dateTime(file.modified)}</span> : null}
                      </span>
                    </label>
                  ))}
                </div>
              ))}
              <div className="row wrap" style={{ gap: 8 }}>
                <button className="btn btn-sm btn-danger" onClick={() => void trashSelected()} disabled={busy || !chosen.size}>
                  <Icon name="trash" size={13} /> Move {chosen.size} cop{chosen.size === 1 ? "y" : "ies"} to the trash
                </button>
                <span className="tiny faint">One copy of each group is kept by default. Nothing is deleted permanently.</span>
              </div>
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}
