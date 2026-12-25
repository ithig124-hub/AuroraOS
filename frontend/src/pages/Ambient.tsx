import { useEffect, useState } from "react";
import type { PageId } from "../components/Shell";
import { Icon } from "../components/Icon";
import { Badge, Sparkline } from "../components/ui";
import { duration, pct } from "../lib/format";
import { relativeDay } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandOverview, SystemSummary } from "../lib/types";

/**
 * Ambient Mode is the same data as the dashboard, with nothing in the way.
 *
 * It shows the clock, the board's real readings and the next few things on the
 * list — and no controls other than leaving. Every value is a live reading; an
 * unavailable sensor says "unavailable" instead of drawing a zero.
 */
export function Ambient({ navigate }: { navigate: (page: PageId) => void }) {
  const [now, setNow] = useState(() => new Date());
  const [fullscreen, setFullscreen] = useState(false);
  const summary = useApi<SystemSummary>("/system/summary", { poll: 15000 });
  const command = useApi<CommandOverview>("/command/overview", { poll: 120000 });

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") navigate("home");
    };
    const onFullscreen = () => setFullscreen(Boolean(document.fullscreenElement));
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFullscreen);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFullscreen);
    };
  }, [navigate]);

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      /* the browser may refuse; the page still works at its normal size */
    }
  }

  const sample = summary.data?.metrics.sample ?? null;
  const storage = summary.data?.storage;
  const storagePct = storage?.capacity ? ((storage.used ?? 0) / storage.capacity) * 100 : null;
  const counts = command.data?.counts;
  const next = command.data?.focus?.[0];

  return (
    <div className="ambient-page">
      <div className="ambient-head">
        <h1 className="ambient-mark">
          <Icon name="moon" size={16} /> Ambient Mode
        </h1>
        <span className="row" style={{ gap: 8 }}>
          <button className="btn btn-sm btn-ghost" onClick={() => void toggleFullscreen()}>
            <Icon name={fullscreen ? "collapse" : "expand"} size={14} />
            {fullscreen ? "Leave full screen" : "Full screen"}
          </button>
          <button className="btn btn-sm" onClick={() => navigate("home")}>
            <Icon name="x" size={14} /> Leave
          </button>
        </span>
      </div>

      <div className="ambient-body">
        <div className="ambient-clock-wrap">
          <p className="ambient-date">
            {now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}
          </p>
          <p className="ambient-clock mono">
            {now.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false })}
            <span className="ambient-seconds">{String(now.getSeconds()).padStart(2, "0")}</span>
          </p>
          <p className="ambient-line">
            {next
              ? `Next: ${next.title}${next.due_date ? ` · ${relativeDay(next.due_date)}` : ""}`
              : "Nothing is waiting on the list right now."}
          </p>
          <div className="row wrap" style={{ gap: 6, justifyContent: "center" }}>
            <Badge tone="neutral">{counts?.open_tasks ?? 0} open tasks</Badge>
            <Badge tone={(counts?.due_today ?? 0) > 0 ? "accent" : "neutral"}>
              {counts?.due_today ?? 0} due today
            </Badge>
            <Badge tone="neutral">{counts?.active_projects ?? 0} projects</Badge>
          </div>
        </div>

        <div className="ambient-grid">
          <AmbientStat
            label="Processor"
            value={summary.data?.metrics.available && sample ? pct(sample.cpu_pct) : "Unavailable"}
            note={sample ? `${sample.cpu_per_core.length} cores` : summary.data?.metrics.reason || "No reading yet"}
            values={sample ? [sample.cpu_pct] : []}
          />
          <AmbientStat
            label="Memory"
            value={summary.data?.metrics.available && sample ? pct(sample.mem_pct) : "Unavailable"}
            note={sample?.mem_total ? `${(sample.mem_used / 1024 ** 3).toFixed(1)} of ${(sample.mem_total / 1024 ** 3).toFixed(1)} GB` : "No reading yet"}
            values={sample ? [sample.mem_pct] : []}
          />
          <AmbientStat
            label="Board"
            value={sample?.temp_c !== null && sample?.temp_c !== undefined ? `${Math.round(sample.temp_c)} °C` : "Unavailable"}
            note={sample?.temp_c === null ? "This board exposes no sensor" : "Live reading"}
            values={[]}
          />
          <AmbientStat
            label="Storage"
            value={storagePct === null ? "Unavailable" : pct(storagePct)}
            note={storage?.capacity ? `${Math.round((storage.used ?? 0) / 1024 ** 3)} GB used` : "No mounted volume"}
            values={[]}
          />
          <AmbientStat
            label="Uptime"
            value={sample ? duration(sample.uptime_s) : "Unavailable"}
            note={summary.data?.host.name ?? "This device"}
            values={[]}
          />
        </div>

        {command.data?.attention.length ? (
          <div className="ambient-attention">
            {command.data.attention.slice(0, 3).map((item) => (
              <p key={item}>
                <Icon name="alert" size={14} /> {item}
              </p>
            ))}
          </div>
        ) : (
          <p className="ambient-clear">
            <Icon name="check" size={14} /> Nothing is asking for attention.
          </p>
        )}
      </div>

      <p className="ambient-foot">
        Escape returns to the dashboard · every value above is a live reading from this device
      </p>
    </div>
  );
}

function AmbientStat({
  label,
  value,
  note,
  values,
}: {
  label: string;
  value: string;
  note: string;
  values: (number | null)[];
}) {
  return (
    <div className="ambient-stat">
      <span className="ambient-stat-label">{label}</span>
      <strong>{value}</strong>
      {values.length ? <Sparkline values={values} height={22} /> : null}
      <span className="ambient-stat-note">{note}</span>
    </div>
  );
}
