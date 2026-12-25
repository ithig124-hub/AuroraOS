import { useEffect, useMemo, useState } from "react";
import { Icon, type IconName } from "../components/Icon";
import { Scene } from "../components/Scene";
import type { PageId } from "../components/Shell";
import { Badge, Bar, Callout, Empty, Sparkline, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { bytes, duration, pct, rate, relative, timeOnly } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { HistoryPoint, SystemSummary, User } from "../lib/types";
import type { StatusBarData } from "../lib/chronicle";

type Props = { navigate: (page: PageId) => void; user: User | null; clock24: boolean; onNamed?: () => void };

type NetworkReport = {
  addresses: { interface: string; family: string; address: string; netmask: string }[];
  interfaces: { interface: string; rx: number; tx: number; errors: number; drops: number }[];
  hostname: string;
};

type WidgetId = "weather" | "clock" | "note" | "storage";

type WeatherDay = {
  date: string;
  code: number | null;
  label: string;
  high_c: number | null;
  low_c: number | null;
};

type WeatherReading = {
  enabled: boolean;
  configured?: boolean;
  available?: boolean;
  reason?: string;
  error?: string;
  place?: string;
  temperature_c?: number | null;
  apparent_c?: number | null;
  humidity?: number | null;
  wind_kmh?: number | null;
  label?: string;
  is_day?: boolean;
  high_c?: number | null;
  low_c?: number | null;
  days?: WeatherDay[];
  source?: string;
  cached?: boolean;
  fetched_at?: string;
};

type PlaceResult = {
  name: string;
  admin1: string;
  country: string;
  latitude: number;
  longitude: number;
  timezone: string;
};

// The Home widget board. Only ids live in settings, so an id the interface no
// longer draws cannot leave a blank tile behind.
const WIDGETS: { id: WidgetId; label: string; note: string }[] = [
  { id: "weather", label: "Weather", note: "An opt-in forecast from Open-Meteo" },
  { id: "clock", label: "Clock", note: "The time, the date and how long this box has been up" },
  { id: "note", label: "Note", note: "One message kept with your settings" },
  { id: "storage", label: "Storage", note: "How full the mounted volumes are" },
];

const ACTIONS: { page: PageId; icon: IconName; label: string }[] = [
  { page: "vault", icon: "vault", label: "Open Vault" },
  { page: "storage", icon: "drive", label: "Storage" },
  { page: "backups", icon: "backup", label: "Backups" },
  { page: "nature", icon: "palette", label: "Nature Studio" },
];

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Still up";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function activityIcon(action: string): IconName {
  if (action.startsWith("auth")) return "lock";
  if (action.startsWith("storage")) return "drive";
  if (action.startsWith("backup")) return "backup";
  if (action.startsWith("nature")) return "palette";
  if (action.startsWith("files") || action.startsWith("file")) return "file";
  if (action.startsWith("apps")) return "apps";
  return "settings";
}

export function Home({ navigate, user, clock24, onNamed }: Props) {
  const { data, error, loading, reload } = useApi<SystemSummary>("/system/summary", { poll: 5000 });
  const history = useApi<{ points: HistoryPoint[] }>("/system/history?range=1h", { poll: 30000 });
  const network = useApi<NetworkReport>("/system/network", { poll: 30000 });
  const [now, setNow] = useState(() => new Date());
  const toast = useToast();
  const [nameDraft, setNameDraft] = useState("");
  const [nameSaving, setNameSaving] = useState(false);
  const [nameSkipped, setNameSkipped] = useState(false);
  const settings = useApi<{ values: Record<string, unknown> }>("/settings");
  const [customizing, setCustomizing] = useState(false);
  const [placeQuery, setPlaceQuery] = useState("");
  const [places, setPlaces] = useState<PlaceResult[] | null>(null);
  const [placeBusy, setPlaceBusy] = useState(false);
  const [noteDraft, setNoteDraft] = useState("");
  const [noteSaving, setNoteSaving] = useState(false);
  const [widgetSaving, setWidgetSaving] = useState(false);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (settings.data) setNoteDraft(String(settings.data.values["home.note"] ?? ""));
  }, [settings.data]);

  async function saveName() {
    const value = nameDraft.trim();
    if (!value) return;
    setNameSaving(true);
    try {
      await api("/settings", { method: "PATCH", body: { values: { "general.owner_name": value } } });
      toast("success", `Hello, ${value}`, "Your name is used in the greeting and the sidebar, and stays on this device.");
      onNamed?.();
    } catch (err) {
      toast("error", "Name not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setNameSaving(false);
    }
  }

  const sample = data?.metrics.sample ?? null;
  const points = history.data?.points ?? [];
  const cpuSeries = useMemo(() => points.map((point) => point.cpu_pct), [points]);
  const memSeries = useMemo(() => points.map((point) => (point.mem_used && point.mem_total ? (point.mem_used / point.mem_total) * 100 : null)), [points]);
  const storage = data?.storage;
  const storagePct = storage && storage.capacity ? ((storage.used ?? 0) / storage.capacity) * 100 : null;
  const volumes = storage?.volumes ?? [];

  const address = useMemo(() => {
    const items = (network.data?.addresses ?? []).filter(
      (item) => item.family === "AF_INET" && !item.address.startsWith("127.") && item.interface !== "lo",
    );
    // Prefer a routable LAN address over the link-local fallback.
    const privateLan = (ip: string) =>
      /^10\./.test(ip) || /^192\.168\./.test(ip) || /^172\.(1[6-9]|2\d|3[01])\./.test(ip);
    return items.find((item) => privateLan(item.address)) ?? items.find((item) => !item.address.startsWith("169.254.")) ?? items[0] ?? null;
  }, [network.data]);

  const name = (user?.display_name ?? "").trim();
  const needsName = Boolean(user) && !name && !nameSkipped;
  const temp = sample?.temp_c;
  const clock = now.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: !clock24 });

  const settingsValues = settings.data?.values ?? {};
  const widgetList = useMemo<WidgetId[]>(() => {
    const raw = settingsValues["home.widgets"];
    if (!Array.isArray(raw)) return [];
    return raw.filter((id): id is WidgetId => WIDGETS.some((widget) => widget.id === id));
  }, [settingsValues]);
  const weatherOn = widgetList.includes("weather");
  // Only asked for when the widget is on the board, and cached for ten minutes
  // on the server, so a dashboard left open is not a stream of requests.
  const weather = useApi<WeatherReading>(weatherOn ? "/weather" : null, { poll: 600000 });

  async function saveWidgets(next: WidgetId[]) {
    setWidgetSaving(true);
    try {
      await api("/settings", { method: "PATCH", body: { values: { "home.widgets": next } } });
      await settings.reload(true);
      if (next.includes("weather")) void weather.reload(true);
    } catch (err) {
      toast("error", "Widgets not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setWidgetSaving(false);
    }
  }

  function toggleWidget(id: WidgetId) {
    const next = widgetList.includes(id) ? widgetList.filter((item) => item !== id) : [...widgetList, id];
    void saveWidgets(next);
  }

  function moveWidget(id: WidgetId, direction: -1 | 1) {
    const index = widgetList.indexOf(id);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= widgetList.length) return;
    const next = [...widgetList];
    [next[index], next[target]] = [next[target], next[index]];
    void saveWidgets(next);
  }

  async function findPlace() {
    const query = placeQuery.trim();
    if (query.length < 2) return;
    setPlaceBusy(true);
    setPlaces(null);
    try {
      const result = await api<{ places: PlaceResult[] }>(`/weather/search?q=${encodeURIComponent(query)}`);
      setPlaces(result.places);
    } catch (err) {
      toast("error", "No place found", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setPlaceBusy(false);
    }
  }

  async function usePlace(place: PlaceResult) {
    setPlaceBusy(true);
    try {
      await api("/settings", {
        method: "PATCH",
        body: {
          values: {
            "home.weather_enabled": true,
            "home.weather_place": [place.name, place.admin1, place.country].filter(Boolean).join(", "),
            "home.weather_lat": place.latitude,
            "home.weather_lon": place.longitude,
          },
        },
      });
      setPlaces(null);
      setPlaceQuery("");
      await settings.reload(true);
      await weather.reload(true);
      toast("success", "Weather added", "The forecast comes from Open-Meteo and is cached for ten minutes.");
    } catch (err) {
      toast("error", "Place not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setPlaceBusy(false);
    }
  }

  async function saveNote() {
    setNoteSaving(true);
    try {
      await api("/settings", { method: "PATCH", body: { values: { "home.note": noteDraft } } });
      await settings.reload(true);
      toast("success", "Note saved", "It stays with your settings, on this device.");
    } catch (err) {
      toast("error", "Note not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setNoteSaving(false);
    }
  }

  function renderWidget(id: WidgetId) {
    if (id === "weather") {
      const reading = weather.data;
      return (
        <article className="glass widget" key="weather">
          <div className="widget-head">
            <span className="label">Weather</span>
            {reading?.available ? <Badge>{reading.cached ? "cached" : "live"}</Badge> : null}
          </div>
          {!reading ? (
            <p className="small muted">{weather.error ? weather.error.message : "Checking the forecast…"}</p>
          ) : !reading.enabled || reading.configured === false ? (
            <>
              <p className="small muted">{reading.reason ?? "Choose a place for the forecast."}</p>
              <form
                className="widget-search"
                onSubmit={(event) => {
                  event.preventDefault();
                  void findPlace();
                }}
              >
                <input
                  aria-label="Place for the weather widget"
                  value={placeQuery}
                  maxLength={80}
                  placeholder="Town or city"
                  onChange={(event) => setPlaceQuery(event.target.value)}
                />
                <button className="btn btn-sm" type="submit" disabled={placeBusy || placeQuery.trim().length < 2}>
                  {placeBusy ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="search" size={13} />} Find
                </button>
              </form>
              {places?.length ? (
                <div className="widget-places">
                  {places.map((place) => (
                    <button
                      key={`${place.latitude},${place.longitude}`}
                      className="widget-place"
                      onClick={() => void usePlace(place)}
                    >
                      <strong>{place.name}</strong>
                      <span className="tiny faint">{[place.admin1, place.country].filter(Boolean).join(", ")}</span>
                    </button>
                  ))}
                </div>
              ) : null}
              <p className="tiny faint">Fetched from Open-Meteo. Nothing is requested until you pick a place.</p>
            </>
          ) : reading.available === false ? (
            <>
              <p className="small">{reading.error ?? "The forecast is unavailable."}</p>
              <button className="link-btn" onClick={() => void weather.reload(true)}>Try again</button>
            </>
          ) : (
            <>
              <div className="widget-weather-main">
                <span className="widget-weather-icon"><Icon name={reading.is_day ? "sun" : "moon"} size={22} /></span>
                <b className="mono">
                  {reading.temperature_c === null || reading.temperature_c === undefined
                    ? "—"
                    : `${Math.round(reading.temperature_c)}°`}
                </b>
                <span className="widget-weather-label">{reading.label ?? "—"}</span>
              </div>
              <p className="small muted truncate">{reading.place || "Chosen place"}</p>
              <div className="widget-facts">
                <span>H {reading.high_c == null ? "—" : `${Math.round(reading.high_c)}°`}</span>
                <span>L {reading.low_c == null ? "—" : `${Math.round(reading.low_c)}°`}</span>
                <span>{reading.humidity == null ? "humidity —" : `${Math.round(reading.humidity)}% humidity`}</span>
                <span>{reading.wind_kmh == null ? "wind —" : `${Math.round(reading.wind_kmh)} km/h`}</span>
              </div>
              {reading.days && reading.days.length > 1 ? (
                <div className="widget-days">
                  {reading.days.slice(1).map((day) => (
                    <span className="widget-day" key={day.date}>
                      <span>{new Date(`${day.date}T12:00:00`).toLocaleDateString(undefined, { weekday: "short" })}</span>
                      <span className="tiny faint">{day.label}</span>
                      <b className="mono">{day.high_c == null ? "—" : `${Math.round(day.high_c)}°`}</b>
                    </span>
                  ))}
                </div>
              ) : null}
              <p className="tiny faint">
                {reading.source ?? "Open-Meteo"} · cached 10 min ·{" "}
                <button className="link-btn" onClick={() => void weather.reload(true)}>refresh</button>
              </p>
            </>
          )}
        </article>
      );
    }

    if (id === "clock") {
      return (
        <article className="glass widget" key="clock">
          <div className="widget-head">
            <span className="label">Clock</span>
            <span className="tiny faint truncate">{data?.host.name ?? "this device"}</span>
          </div>
          <b className="widget-clock mono">{clock}</b>
          <p className="small muted">{now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</p>
          <div className="widget-facts">
            <span>{sample ? `up ${duration(sample.uptime_s)}` : "uptime —"}</span>
            <span>{network.data?.hostname ?? "hostname —"}</span>
          </div>
        </article>
      );
    }

    if (id === "note") {
      return (
        <article className="glass widget" key="note">
          <div className="widget-head">
            <span className="label">Note</span>
            <button
              className="link-btn"
              onClick={() => void saveNote()}
              disabled={noteSaving || noteDraft === String(settingsValues["home.note"] ?? "")}
            >
              {noteSaving ? "saving…" : "Save"}
            </button>
          </div>
          <textarea
            className="widget-note"
            aria-label="Home note"
            value={noteDraft}
            maxLength={400}
            rows={4}
            placeholder="A line that should be waiting for you."
            onChange={(event) => setNoteDraft(event.target.value)}
          />
          <p className="tiny faint">Kept with your settings, on this device.</p>
        </article>
      );
    }

    return (
      <article className="glass widget" key="storage">
        <div className="widget-head">
          <span className="label">Storage</span>
          <Badge>{volumes.length} mounted</Badge>
        </div>
        <b className="widget-clock mono">{storagePct == null ? "—" : `${Math.round(storagePct)}%`}</b>
        <Bar value={storagePct} tone={(storagePct ?? 0) > 90 ? "danger" : "accent"} label="Home storage usage" />
        <p className="small muted">
          {storage
            ? `${bytes(storage.used)} of ${bytes(storage.capacity)} across ${storage.count} volume${storage.count === 1 ? "" : "s"}`
            : "Storage is unavailable."}
        </p>
        <button className="link-btn" onClick={() => navigate("storage")}>Open Storage</button>
      </article>
    );
  }

  return (
    <div className="page home-page">
      <section className="home-hero">
        <Scene className="home-hero-art" />
        <div className="home-hero-scrim" aria-hidden="true" />
        <div className="home-hero-inner">
          <div className="hero-copy">
            <h1>{name ? `${greeting()}, ${name}` : greeting()}</h1>
            <p className="hero-lede">Your data. Your control. Your Aurora.</p>
            <div className="hero-meta">
              <span><Icon name="home" size={14} /> {data?.host.name ?? "this device"}</span>
              <span><Icon name="drive" size={14} /> {storage ? `${storage.mounted}/${storage.count} mounted` : "storage unavailable"}</span>
              <span><Icon name="clock" size={14} /> {sample ? duration(sample.uptime_s) : "connecting"}</span>
            </div>
          </div>
          <div className="hero-clock">
            <span className="hero-date">{now.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}</span>
            <b className="mono">{clock}</b>
            {temp !== null && temp !== undefined ? (
              <span className="hero-temp"><Icon name="thermometer" size={15} /> {temp.toFixed(0)}°C</span>
            ) : (
              <span className="hero-temp quiet"><Icon name="wifi" size={15} /> local</span>
            )}
          </div>
        </div>
      </section>

      <ChronicleHomeCard navigate={navigate} />

      {needsName ? (
        <section className="glass panel">
          <div className="card-head">
            <div>
              <span className="label">First run</span>
              <h2>What should Aurora call you?</h2>
            </div>
            <button className="icon-btn" onClick={() => setNameSkipped(true)} aria-label="Dismiss the name prompt">
              <Icon name="x" size={16} />
            </button>
          </div>
          <p className="small muted">
            Your name replaces the generic "Administrator" in the greeting and the sidebar. Aurora has no accounts, keeps it on this device only, and never sends it anywhere.
          </p>
          <form
            className="row wrap"
            style={{ gap: 8, marginTop: 10 }}
            onSubmit={(event) => {
              event.preventDefault();
              void saveName();
            }}
          >
            <input
              aria-label="Your name"
              value={nameDraft}
              maxLength={48}
              placeholder="e.g. Ithiel"
              onChange={(event) => setNameDraft(event.target.value)}
              style={{ flex: "1 1 220px", maxWidth: 300 }}
            />
            <button className="btn btn-primary" type="submit" disabled={nameSaving || !nameDraft.trim()}>
              {nameSaving ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="user" size={14} />} Save name
            </button>
            <button className="btn btn-ghost" type="button" onClick={() => setNameSkipped(true)}>Skip for now</button>
          </form>
        </section>
      ) : null}

      {error ? (
        <Callout tone="danger" title="Live status unavailable">
          {error.message}
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-sm" onClick={() => void reload()}><Icon name="refresh" size={14} /> Retry</button>
          </div>
        </Callout>
      ) : null}

      {data && !data.metrics.available ? (
        <Callout tone="warn" title="Metrics are still warming up">
          {data.metrics.reason ?? "The sampler has not produced a reading yet."}
        </Callout>
      ) : null}

      <section className="widget-board" aria-label="Home widgets">
        <div className="widget-bar">
          <span className="label">Widgets</span>
          <div className="row" style={{ gap: 8 }}>
            {widgetSaving ? <span className="tiny faint">saving…</span> : null}
            <button className="link-btn" onClick={() => setCustomizing((open) => !open)} aria-expanded={customizing}>
              {customizing ? "Done" : widgetList.length ? "Customise" : "Add a widget"}
            </button>
          </div>
        </div>

        {customizing ? (
          <div className="glass panel widget-config">
            <p className="small muted">
              Pick what sits under the greeting and the order it appears in. Everything else on the dashboard stays where it is.
            </p>
            <div className="widget-choices">
              {WIDGETS.map((widget) => {
                const position = widgetList.indexOf(widget.id);
                return (
                  <div className="widget-choice" key={widget.id}>
                    <label className="widget-check">
                      <input
                        type="checkbox"
                        checked={position >= 0}
                        disabled={widgetSaving}
                        onChange={() => toggleWidget(widget.id)}
                      />
                      <span>
                        <strong>{widget.label}</strong>
                        <span className="tiny faint">{widget.note}</span>
                      </span>
                    </label>
                    {position >= 0 ? (
                      <span className="widget-move">
                        <button
                          className="icon-btn"
                          disabled={widgetSaving || position === 0}
                          aria-label={`Move ${widget.label} earlier`}
                          onClick={() => moveWidget(widget.id, -1)}
                        >
                          <Icon name="chevronLeft" size={13} />
                        </button>
                        <button
                          className="icon-btn"
                          disabled={widgetSaving || position === widgetList.length - 1}
                          aria-label={`Move ${widget.label} later`}
                          onClick={() => moveWidget(widget.id, 1)}
                        >
                          <Icon name="chevronRight" size={13} />
                        </button>
                      </span>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        ) : null}

        {widgetList.length ? (
          <div className="widget-grid">{widgetList.map((id) => renderWidget(id))}</div>
        ) : !customizing ? (
          <button className="widget-empty" onClick={() => setCustomizing(true)}>
            <Icon name="plus" size={15} /> Add a weather, clock, note or storage widget
          </button>
        ) : null}
      </section>

      <section className="home-primary">
        <article className="glass panel overview-card">
          <div className="card-head">
            <div>
              <span className="label">Live</span>
              <h2>System Overview</h2>
            </div>
            <Badge tone={sample ? "ok" : "neutral"} dot>{sample ? "healthy" : "warming up"}</Badge>
          </div>

          <div className="gauge-row">
            <Gauge value={sample?.cpu_pct ?? null} label="CPU" detail={`${data?.host.cpu_count ?? "—"} threads`} tone="var(--accent)" />
            <Gauge value={sample?.mem_pct ?? null} label="Memory" detail={sample ? `${bytes(sample.mem_used)} / ${bytes(sample.mem_total)}` : "unavailable"} tone="var(--accent-2)" />
            <Gauge value={storagePct} label="Storage" detail={storage ? `${bytes(storage.used)} / ${bytes(storage.capacity)}` : "no volumes"} tone="var(--accent-3)" />
            <div className="gauge gauge-temp">
              <div className="temp-plate">
                <Icon name="thermometer" size={19} />
                <b>{temp !== null && temp !== undefined ? `${temp.toFixed(0)}°C` : "—"}</b>
              </div>
              <strong>Temp</strong>
              <span className="gauge-detail">{data?.capabilities.temperature ? "board sensor" : "not exposed"}</span>
            </div>
          </div>

          <div className="overview-chart">
            <Sparkline values={cpuSeries.length ? cpuSeries : memSeries} height={52} />
            <div className="overview-legend">
              <span><i style={{ background: "var(--accent)" }} /> CPU {sample ? pct(sample.cpu_pct) : "—"}</span>
              <span><i style={{ background: "var(--accent-2)" }} /> Memory {sample ? pct(sample.mem_pct) : "—"}</span>
              <span className="right">{points.length ? `${points.length} samples · 1h` : "collecting history"}</span>
            </div>
          </div>
        </article>

        <article className="glass panel drives-card">
          <div className="card-head">
            <div>
              <span className="label">Storage</span>
              <h2>Connected Drives</h2>
            </div>
            <button className="link-btn" onClick={() => navigate("storage")}>View all</button>
          </div>

          {!volumes.length ? (
            <Empty icon="drive" title={storage?.count ? "Nothing mounted" : "No drives detected"}>
              {storage?.count ? "Drives stay unmounted until you approve them." : "Connect USB storage and rescan. Aurora never formats automatically."}
            </Empty>
          ) : (
            <div className="drive-list">
              {volumes.slice(0, 3).map((volume) => (
                <button className="drive-row" key={volume.stable_id} onClick={() => navigate("storage")}>
                  <span className="drive-ico"><Icon name={volume.removable ? "plug" : "drive"} size={17} /></span>
                  <span className="drive-main">
                    <span className="drive-title">
                      <strong className="truncate">{volume.display_name}</strong>
                      <span className={`drive-state ${volume.state}`}>{volume.state}</span>
                    </span>
                    <span className="drive-path truncate">{volume.mountpoint ?? volume.device ?? volume.stable_id}</span>
                    <Bar value={volume.percent} tone={(volume.percent ?? 0) > 90 ? "danger" : (volume.percent ?? 0) > 75 ? "warn" : "accent"} label={`${volume.display_name} capacity`} />
                    <span className="drive-foot">
                      <span>{volume.size ? `${bytes(volume.used)} of ${bytes(volume.size)}` : "capacity unavailable"}</span>
                      <b>{volume.percent === null ? "—" : `${Math.round(volume.percent)}%`}</b>
                    </span>
                  </span>
                </button>
              ))}
              {volumes.length > 3 ? (
                <button className="link-btn drive-more" onClick={() => navigate("storage")}>+{volumes.length - 3} more volumes</button>
              ) : null}
            </div>
          )}
        </article>

        <article className="glass panel quick-card">
          <div className="card-head">
            <div>
              <span className="label">Shortcuts</span>
              <h2>Quick Actions</h2>
            </div>
          </div>
          <div className="quick-grid">
            {ACTIONS.map((action) => (
              <button key={action.page} className="quick-tile" onClick={() => navigate(action.page)}>
                <span className="quick-ico"><Icon name={action.icon} size={19} /></span>
                <span>{action.label}</span>
              </button>
            ))}
          </div>
        </article>
      </section>

      <section className="home-bottom">
        <article className="glass panel activity-card">
          <div className="card-head">
            <div>
              <span className="label">Journal</span>
              <h2>Recent Activity</h2>
            </div>
            <Badge>{data?.active_jobs.length ? `${data.active_jobs.length} running` : "quiet"}</Badge>
          </div>

          {data?.active_jobs.length ? (
            <div className="job-stack">
              {data.active_jobs.map((job) => (
                <div className="job-row" key={job.id}>
                  <span className="ico"><Icon name={job.kind === "backup" ? "backup" : "upload"} size={15} /></span>
                  <div className="meta grow">
                    <strong>{job.title}</strong>
                    <span>{job.message || job.kind}</span>
                    <Bar value={job.progress} label={`${job.title} progress`} />
                  </div>
                  <b className="mono">{job.progress.toFixed(0)}%</b>
                </div>
              ))}
              <div className="divider" />
            </div>
          ) : null}

          {!data?.recent_activity.length ? (
            <Empty icon="history" title="No audited actions yet">
              Storage changes, backups and settings edits are recorded locally.
            </Empty>
          ) : (
            <div className="activity-list">
              {data.recent_activity.slice(0, 5).map((entry, index) => (
                <div className="activity-row" key={`${entry.ts}-${index}`}>
                  <span className="ico" style={{ color: entry.outcome === "ok" ? "var(--accent)" : "var(--warn)" }}>
                    <Icon name={activityIcon(entry.action)} size={14} />
                  </span>
                  <div className="meta grow">
                    <strong>{entry.action.replace(/[._]/g, " ")}</strong>
                    <span>{entry.actor}{entry.target ? ` · ${entry.target}` : ""}</span>
                  </div>
                  <span className="when">{relative(entry.ts)}</span>
                </div>
              ))}
            </div>
          )}
        </article>

        <article className="glass panel network-card">
          <div className="card-head">
            <div>
              <span className="label">Connection</span>
              <h2>Network</h2>
            </div>
            <Badge tone="ok" dot>connected</Badge>
          </div>

          <div className="net-head">
            <span className="net-ico"><Icon name="wifi" size={20} /></span>
            <div>
              <strong>{address?.interface ?? "local interface"}</strong>
              <span className="mono">{address?.address ?? "address unavailable"}</span>
            </div>
          </div>

          <dl className="net-stats">
            <div><dt>Download</dt><dd className="mono">{rate(sample?.net_rx ?? null)}</dd></div>
            <div><dt>Upload</dt><dd className="mono">{rate(sample?.net_tx ?? null)}</dd></div>
            <div><dt>Hostname</dt><dd className="mono">{network.data?.hostname ?? data?.host.name ?? "—"}</dd></div>
          </dl>

          <div className="net-spark">
            <Sparkline values={points.map((point) => point.net_rx)} height={48} tone="var(--accent-2)" />
          </div>
          <p className="tiny faint">Loopback and bridged interfaces are hidden. Nothing leaves your LAN unless you configure it.</p>
        </article>

        <article className="nature-teaser">
          <Scene className="nature-teaser-art" />
          <div className="nature-teaser-scrim" aria-hidden="true" />
          <div className="nature-teaser-body">
            <span className="label">Nature Studio</span>
            <h2>Explore.<br />Build.<br />Grow.</h2>
            <p>Wallpapers, glass and six complete looks.</p>
            <button className="btn btn-sm" onClick={() => navigate("nature")}>
              Open studio <Icon name="arrowUpRight" size={14} />
            </button>
          </div>
        </article>
      </section>

      <p className="home-foot tiny faint">
        {loading && !data ? "Reading live telemetry…" : `Last sample ${data?.sampled_at ? timeOnly(data.sampled_at) : "—"} · Aurora ${data ? "is serving this page locally" : "is connecting"}`}
      </p>
    </div>
  );
}

function ChronicleHomeCard({ navigate }: { navigate: (page: PageId) => void }) {
  const { data, error } = useApi<StatusBarData>("/status/bar", { poll: 6000 });
  const chronicle = data?.chronicle;
  const connected = Boolean(chronicle?.connected);
  const stale = !chronicle && Boolean(error);
  const message = chronicle?.message ?? (stale
    ? "Aurora could not read the Chronicle status right now. It keeps trying in the background."
    : "Aurora looks for Chronicle on the local network by itself and keeps trying in the background.");
  return (
    <section className={`glass panel chron-home ${connected ? "is-on" : "is-off"}`}>
      <span className={`chron-orb ${connected ? "on" : "off"}`} aria-hidden="true">
        <Icon name={connected ? "check" : "archive"} size={22} />
      </span>
      <div className="grow">
        <span className="label">Chronicle</span>
        <h2>{connected ? "Chronicle is connected" : "Chronicle is not connected"}</h2>
        <p className="small muted">{message}</p>
      </div>
      <div className="chron-home-side">
        <Badge tone={connected ? "ok" : "warn"} dot>{connected ? "Connected" : stale ? "Unavailable" : "Looking"}</Badge>
        <button className="btn btn-primary btn-sm" onClick={() => navigate("chronicle")}>
          Open Chronicle <Icon name="chevronRight" size={14} />
        </button>
      </div>
    </section>
  );
}

function Gauge({ value, label, detail, tone }: { value: number | null; label: string; detail: string; tone: string }) {
  const size = 84;
  const stroke = 6;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const ratio = value === null ? 0 : Math.min(1, Math.max(0, value / 100));

  return (
    <div className="gauge" style={{ color: tone }}>
      <div className="gauge-ring">
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
          <circle className="gauge-track" cx={size / 2} cy={size / 2} r={radius} />
          <circle
            className="gauge-value-ring"
            cx={size / 2}
            cy={size / 2}
            r={radius}
            strokeDasharray={circumference}
            strokeDashoffset={circumference * (1 - ratio)}
          />
        </svg>
        <b>{value === null ? "—" : `${Math.round(value)}%`}</b>
      </div>
      <strong>{label}</strong>
      <span className="gauge-detail">{detail}</span>
    </div>
  );
}
