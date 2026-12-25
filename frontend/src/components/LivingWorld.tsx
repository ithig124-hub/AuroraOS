import { Badge, Callout } from "./ui";
import { useApi } from "../lib/hooks";

/**
 * Living World: an ambient reading of the board's own state.
 *
 * It renders only what the server could actually see. With no place configured
 * it says so and falls back to a clock band, labelled as a clock band — the
 * panel never draws a sunrise it did not observe.
 */

type Living = {
  clock: { local: string; utc: string; day: string; timezone: string };
  sun: { available: boolean; reason: string; altitude_deg: number | null; basis: string };
  moment: { id: string; label: string; note: string; basis: string };
  season: { available: boolean; id: string | null; label: string; reason: string };
  activity: {
    available: boolean;
    state: string;
    label: string;
    reason: string;
    cpu_pct: number | null;
    load1: number | null;
  };
  scene: { key: string; tint: string; glow: string; text: string };
  place: string;
  sources: string[];
  checked_at: string;
  note: string;
};

export function LivingWorld() {
  const { data, error } = useApi<Living>("/living", { poll: 60000 });

  if (error) {
    return (
      <Callout tone="danger" title="Living World is not reachable">
        {error.message}
      </Callout>
    );
  }
  if (!data) {
    return <p className="small muted">Reading the room…</p>;
  }

  return (
    <div className="glass panel">
      <div
        className="row between wrap"
        style={{
          gap: 12,
          padding: 16,
          borderRadius: 14,
          background: `linear-gradient(135deg, ${data.scene.tint}, ${data.scene.glow})`,
        }}
      >
        <div>
          <p className="eyebrow" style={{ margin: 0 }}>
            {data.clock.local} · {data.clock.timezone || "local time"}
          </p>
          <h2 style={{ margin: "4px 0" }}>{data.moment.label}</h2>
          <p className="small" style={{ margin: 0, opacity: 0.85 }}>
            {data.moment.note}
          </p>
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          <Badge tone="neutral">{data.season.available ? data.season.label : "Season unavailable"}</Badge>
          <Badge tone={data.activity.state === "busy" ? "warn" : "ok"}>
            {data.activity.available ? data.activity.label : "Load unavailable"}
          </Badge>
        </div>
      </div>

      <div className="timeline-feed" style={{ marginTop: 12 }}>
        <div className="tl-item">
          <span className="tl-ico">☀</span>
          <div className="tl-body">
            <div className="tl-head">
              <strong>Sun</strong>
              <span className="tiny faint">
                {data.sun.available ? `${data.sun.altitude_deg!.toFixed(1)}° above horizon` : "not observed"}
              </span>
            </div>
            <p className="small muted">{data.sun.available ? data.sun.basis : data.sun.reason}</p>
          </div>
        </div>
        <div className="tl-item">
          <span className="tl-ico">◈</span>
          <div className="tl-body">
            <div className="tl-head">
              <strong>Board load</strong>
              <span className="tiny faint">
                {data.activity.available
                  ? `${data.activity.cpu_pct}% CPU${data.activity.load1 !== null ? ` · load ${data.activity.load1}` : ""}`
                  : "unavailable"}
              </span>
            </div>
            <p className="small muted">
              {data.activity.available
                ? "Sampled from this device with psutil; the first reading after a restart can be 0%."
                : data.activity.reason}
            </p>
          </div>
        </div>
        <div className="tl-item">
          <span className="tl-ico">◇</span>
          <div className="tl-body">
            <div className="tl-head">
              <strong>Where this comes from</strong>
            </div>
            <p className="small muted">
              {data.sources.join(" · ")}
              {data.place ? ` · place: ${data.place}` : ""}
            </p>
            <p className="small muted">{data.moment.basis}</p>
          </div>
        </div>
      </div>

      <p className="tiny faint">{data.note}</p>
    </div>
  );
}
