import { useEffect, useState } from "react";
import { Icon } from "./Icon";
import type { PageId } from "./Shell";
import { useApi } from "../lib/hooks";
import type { StatusBarData } from "../lib/chronicle";

/** The slim top bar: time, Wi-Fi, battery and whether Chronicle is connected. */
export function StatusBar({ navigate }: { navigate: (page: PageId) => void }) {
  const { data, error } = useApi<StatusBarData>("/status/bar", { poll: 5000 });
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const chronicle = data?.chronicle;
  const connected = Boolean(chronicle?.connected);
  const stale = !chronicle && Boolean(error);
  const chronicleText = chronicle ? (connected ? "Connected" : "Not connected") : stale ? "Unavailable" : "Checking…";
  const wifi = data?.wifi;
  const battery = data?.battery;
  const timeText = now.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const dateText = now.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });

  return (
    <div className="status-strip" role="status" aria-label="Aurora status bar">
      <button
        type="button"
        className={`status-pill chronicle ${connected ? "on" : "off"}`}
        onClick={() => navigate("chronicle")}
        title={chronicle?.message ?? (stale ? error?.message ?? "Chronicle status is unavailable right now." : "Chronicle connection status")}
        aria-label={`Chronicle: ${chronicleText}. Open Chronicle status.`}
      >
        <span className="status-dot" aria-hidden="true" />
        <Icon name="archive" size={14} />
        <span className="status-key">Chronicle</span>
        <strong>{chronicleText}</strong>
      </button>

      <span
        className={`status-pill ${wifi?.connected ? "ok" : "warn"}`}
        title={wifi?.address ? `${wifi.interface ?? "LAN"} · ${wifi.address}` : "No LAN address"}
      >
        <Icon name="wifi" size={14} />
        <span className="status-key">Wi-Fi</span>
        <strong>{wifi ? (wifi.connected ? wifi.label : "Offline") : "…"}</strong>
      </span>

      <span className="status-pill" title={battery?.present ? battery.label : "Running on mains power"}>
        <Icon name={battery?.present ? "power" : "plug"} size={14} />
        <span className="status-key">Battery</span>
        <strong>
          {battery
            ? battery.present
              ? `${battery.percent ?? "—"}%${battery.charging ? " ⚡" : ""}`
              : battery.label
            : "…"}
        </strong>
      </span>

      <span className="status-pill clock" title={data ? `${data.hostname} · ${data.timezone}` : undefined}>
        <Icon name="clock" size={14} />
        <strong className="mono">{timeText}</strong>
        <span className="status-date">{dateText}</span>
      </span>
    </div>
  );
}
