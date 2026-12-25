import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Confirm } from "../components/command";
import { Badge, Callout, Empty, Modal, Ring, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";

type Activity = "run" | "walk" | "cycle" | "gym";

type Point = { lat: number; lng: number; t?: number; acc?: number; alt?: number };

type Split = {
  index: number;
  distance_m: number;
  duration_s: number | null;
  pace_s: number | null;
  partial: boolean;
};

type SessionSummary = {
  id: string;
  activity: Activity;
  activity_label: string;
  date: string;
  started_at: string;
  distance_m: number;
  distance_km: number;
  duration_s: number;
  moving_s: number;
  elevation_gain_m: number;
  calories: number;
  avg_pace_s: number | null;
  best_pace_s: number | null;
  has_route: boolean;
  route_points: number;
  notes: string;
  source: "gps" | "manual" | "gpx";
  created_at: string;
};

type SessionDetail = SessionSummary & {
  route: Point[];
  splits: { km: Split[]; m400: Split[]; m100: Split[] };
  splits_note: string;
};

type RecordBest = {
  session_id: string;
  date: string;
  distance_m?: number;
  duration_s: number;
  pace_s?: number;
  moving_s?: number;
};

type Overview = {
  today: string;
  activities: { id: Activity; label: string }[];
  goal: { weekly_goal_km: number; weight_kg: number; calories_note: string };
  week: { start: string; end: string; distance_m: number; goal_m: number; sessions: number; progress_pct: number; met: boolean };
  streak_weeks: number;
  month: { month: string; distance_m: number; duration_s: number; sessions: number };
  last_7_days: { date: string; distance_m: number; sessions: number }[];
  last_12_weeks: { week_start: string; distance_m: number; sessions: number; goal_m: number; met: boolean }[];
  records: { longest_run: RecordBest | null; best_1km: RecordBest | null; best_5km: RecordBest | null; best_400m: RecordBest | null };
  totals: { sessions: number; distance_m: number; duration_s: number; moving_s: number; elevation_gain_m: number; calories: number };
  by_activity: Record<string, { sessions: number; distance_m: number; duration_s: number }>;
  sessions: SessionSummary[];
  empty: boolean;
  empty_hint: string;
};

const ACTIVITIES: { id: Activity; label: string }[] = [
  { id: "run", label: "Run" },
  { id: "walk", label: "Walk" },
  { id: "cycle", label: "Cycle" },
  { id: "gym", label: "Gym" },
];

/* ---------------- formatting helpers ---------------- */

function localDay(d = new Date()): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function localDateTime(d = new Date()): string {
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  const ss = String(d.getSeconds()).padStart(2, "0");
  return `${localDay(d)}T${hh}:${mm}:${ss}`;
}

function km(meters: number, digits = 2): string {
  return `${(meters / 1000).toFixed(digits)} km`;
}

function clock(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  return `${m}:${String(sec).padStart(2, "0")}`;
}

function pace(secondsPerKm: number | null | undefined): string {
  if (secondsPerKm === null || secondsPerKm === undefined || !Number.isFinite(secondsPerKm)) return "—";
  const s = Math.round(secondsPerKm);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} /km`;
}

function dayLabel(iso: string): string {
  const date = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

function shortDay(iso: string): string {
  const date = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function haversine(a: Point, b: Point): number {
  const R = 6371000;
  const toRad = (v: number) => (v * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLng = toRad(b.lng - a.lng);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

function routeDistance(points: Point[]): number {
  let total = 0;
  for (let i = 1; i < points.length; i += 1) total += haversine(points[i - 1], points[i]);
  return total;
}

/* ---------------- map ---------------- */

function RouteMap({ points, live = false }: { points: Point[]; live?: boolean }) {
  const width = 320;
  const height = 168;
  const pad = 14;
  if (points.length < 2) {
    return (
      <div className="sport-map-empty">
        <Icon name="route" size={20} />
        <span>{live ? "Waiting for GPS points. Stand outside for a better fix." : "No GPS route for this session."}</span>
      </div>
    );
  }
  const lats = points.map((p) => p.lat);
  const lngs = points.map((p) => p.lng);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const minLng = Math.min(...lngs);
  const maxLng = Math.max(...lngs);
  const latSpan = Math.max(maxLat - minLat, 0.0001);
  const lngSpan = Math.max(maxLng - minLng, 0.0001);
  // Keep the aspect close to reality so the track is not stretched.
  const scale = Math.min((width - pad * 2) / lngSpan, (height - pad * 2) / latSpan);
  const offsetX = (width - lngSpan * scale) / 2;
  const offsetY = (height - latSpan * scale) / 2;
  const xy = (point: Point): [number, number] => [
    offsetX + (point.lng - minLng) * scale,
    height - offsetY - (point.lat - minLat) * scale,
  ];
  const coords = points.map(xy);
  const path = coords.map(([x, y], index) => `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const first = coords[0];
  const last = coords[coords.length - 1];
  return (
    <svg
      className="sport-map"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`Route map with ${points.length} GPS points, ${km(routeDistance(points))} long`}
    >
      <rect x="0" y="0" width={width} height={height} rx="14" className="sport-map-bg" />
      <path d={path} className="sport-map-track" />
      <circle cx={first[0]} cy={first[1]} r="4" className="sport-map-start" />
      <circle cx={last[0]} cy={last[1]} r="4.5" className="sport-map-end" />
      {live ? <circle cx={last[0]} cy={last[1]} r="8" className="sport-map-pulse" /> : null}
    </svg>
  );
}

/* ---------------- charts ---------------- */

function WeekBars({ days }: { days: Overview["last_7_days"] }) {
  const max = Math.max(...days.map((d) => d.distance_m), 1);
  return (
    <div className="sport-bars" role="img" aria-label="Distance for the last seven days">
      {days.map((day) => {
        const height = Math.round((day.distance_m / max) * 100);
        return (
          <div className="sport-bar-col" key={day.date} title={`${dayLabel(day.date)}: ${km(day.distance_m)} · ${day.sessions} session(s)`}>
            <span className="sport-bar-value">{day.distance_m > 0 ? (day.distance_m / 1000).toFixed(1) : ""}</span>
            <div className="sport-bar-track">
              <i style={{ height: `${Math.max(day.distance_m > 0 ? 4 : 0, height)}%` }} />
            </div>
            <span className="sport-bar-label">{new Date(`${day.date}T12:00:00`).toLocaleDateString(undefined, { weekday: "short" })}</span>
          </div>
        );
      })}
    </div>
  );
}

function WeekWeeks({ weeks, goalM }: { weeks: Overview["last_12_weeks"]; goalM: number }) {
  const max = Math.max(...weeks.map((w) => w.distance_m), goalM, 1);
  return (
    <div className="sport-weeks" role="img" aria-label="Weekly distance for the last twelve weeks">
      <div className="sport-weeks-plot">
        <span className="sport-goal-line" style={{ bottom: `${(goalM / max) * 100}%` }} title={`Weekly goal ${km(goalM, 1)}`} />
        {weeks.map((week) => {
          const height = Math.round((week.distance_m / max) * 100);
          return (
            <div
              className={`sport-week-col ${week.met ? "met" : ""}`}
              key={week.week_start}
              title={`Week of ${shortDay(week.week_start)}: ${km(week.distance_m)} · ${week.sessions} session(s)`}
            >
              <i style={{ height: `${Math.max(week.distance_m > 0 ? 3 : 0, height)}%` }} />
            </div>
          );
        })}
      </div>
      <div className="sport-weeks-labels">
        <span>{shortDay(weeks[0]?.week_start ?? "")}</span>
        <span>This week</span>
      </div>
    </div>
  );
}

/* ---------------- stage: record ---------------- */

type RecordStage = "gps" | "manual" | "import";

export function SportsTracker() {
  const toast = useToast();
  const today = useMemo(() => localDay(), []);
  const overview = useApi<Overview>(`/hub/sport/overview?today=${encodeURIComponent(today)}`);
  const [selected, setSelected] = useState<string | null>(null);
  const [removing, setRemoving] = useState<SessionSummary | null>(null);

  const refresh = useCallback(async () => {
    await overview.reload(true);
  }, [overview]);

  return (
    <div className="page sport-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal Hub · Sports tracker</p>
          <h1>Sports tracker</h1>
          <p className="page-lede">
            Record a run, walk, cycle or gym session. GPS runs keep their route, splits, elevation and a simple map.
            Everything is stored on this device, needs no account and works offline.
          </p>
        </div>
        <div className="page-actions">
          <a className="btn btn-sm" href="#/sports">
            <Icon name="ball" size={14} /> Sports Centre
          </a>
          <a className="btn btn-sm btn-ghost" href="#/hub">
            Personal Hub
          </a>
        </div>
      </div>

      {overview.error ? (
        <Callout tone="danger" title="The sports tracker is not reachable">
          {overview.error.message}
        </Callout>
      ) : null}

      {!overview.data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading your sessions…</span>
        </div>
      ) : (
        <>
          <ProgressHeader overview={overview.data} onGoalSaved={refresh} />
          <RecordPanel onSaved={async (id) => { await refresh(); setSelected(id); }} />
          <div className="sport-two-col">
            <section className="glass panel stack">
              <div className="card-head">
                <div>
                  <span className="label">Last 7 days</span>
                  <h2>Daily distance</h2>
                </div>
                <Badge tone="info">kilometres</Badge>
              </div>
              <WeekBars days={overview.data.last_7_days} />
            </section>
            <section className="glass panel stack">
              <div className="card-head">
                <div>
                  <span className="label">Last 12 weeks</span>
                  <h2>Weekly distance</h2>
                </div>
                <Badge tone={overview.data.week.met ? "ok" : "neutral"}>goal {km(overview.data.goal.weekly_goal_km * 1000, 0)}</Badge>
              </div>
              <WeekWeeks weeks={overview.data.last_12_weeks} goalM={overview.data.week.goal_m} />
            </section>
          </div>
          <RecordsPanel records={overview.data.records} onOpen={(id) => setSelected(id)} />
          <HistoryPanel
            overview={overview.data}
            onOpen={(id) => setSelected(id)}
            onDelete={(session) => setRemoving(session)}
          />
        </>
      )}

      {selected ? (
        <SessionDetailModal
          id={selected}
          onClose={() => setSelected(null)}
          onDelete={(session) => {
            setSelected(null);
            setRemoving(session);
          }}
        />
      ) : null}

      {removing ? (
        <Confirm
          title={`Delete this ${removing.activity_label.toLowerCase()}?`}
          body={`${km(removing.distance_m)} on ${removing.date}. The session and its route are removed from this device for good.`}
          confirmLabel="Delete session"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/hub/sport/sessions/${removing.id}?confirm=true`, { method: "DELETE" });
            setRemoving(null);
            toast("success", "Session deleted", `${removing.activity_label} · ${removing.date}`);
            await refresh();
          }}
        />
      ) : null}
    </div>
  );
}

/* ---------------- progress header ---------------- */

function ProgressHeader({ overview, onGoalSaved }: { overview: Overview; onGoalSaved: () => Promise<void> }) {
  const toast = useToast();
  const [goalDraft, setGoalDraft] = useState(String(overview.goal.weekly_goal_km));
  const [savingGoal, setSavingGoal] = useState(false);
  useEffect(() => setGoalDraft(String(overview.goal.weekly_goal_km)), [overview.goal.weekly_goal_km]);

  async function saveGoal() {
    const value = Number(goalDraft);
    if (!Number.isFinite(value) || value < 1 || value > 1000) {
      toast("error", "Goal not saved", "Enter a weekly goal between 1 and 1000 km.");
      return;
    }
    setSavingGoal(true);
    try {
      await api("/settings", { method: "PATCH", body: { values: { "sport.weekly_goal_km": value } } });
      toast("success", "Weekly goal saved", `${value} km per week.`);
      await onGoalSaved();
    } catch (err) {
      toast("error", "Goal not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSavingGoal(false);
    }
  }

  const week = overview.week;
  return (
    <>
      <div className="sport-hero-grid">
        <section className="glass panel sport-goal-card">
          <Ring value={week.progress_pct} size={112} label="of weekly goal" />
          <div className="grow stack" style={{ gap: 6 }}>
            <span className="label">This week</span>
            <strong className="sport-big">{km(week.distance_m)}</strong>
            <span className="small muted">
              of {km(week.goal_m, 1)} goal · {week.sessions} session{week.sessions === 1 ? "" : "s"} · week of {shortDay(week.start)}
            </span>
            <div className="row wrap" style={{ gap: 8, alignItems: "flex-end", marginTop: 4 }}>
              <label className="small" style={{ display: "grid", gap: 4 }}>
                <span className="tiny faint">Weekly goal (km)</span>
                <input
                  type="number"
                  min={1}
                  max={1000}
                  step={1}
                  value={goalDraft}
                  aria-label="Weekly goal in kilometres"
                  onChange={(event) => setGoalDraft(event.target.value)}
                  style={{ width: 96 }}
                />
              </label>
              <button className="btn btn-sm" onClick={() => void saveGoal()} disabled={savingGoal || Number(goalDraft) === overview.goal.weekly_goal_km}>
                {savingGoal ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="save" size={13} />} Save goal
              </button>
            </div>
          </div>
        </section>

        <section className="glass panel sport-streak-card">
          <div className="row between" style={{ alignItems: "flex-start" }}>
            <div>
              <span className="label">Weekly streak</span>
              <div className="sport-streak-value">
                {overview.streak_weeks} <span>week{overview.streak_weeks === 1 ? "" : "s"}</span>
              </div>
            </div>
            <span className="room-icon"><Icon name="flame" size={20} /></span>
          </div>
          <p className="small muted">
            {overview.streak_weeks > 0
              ? "Consecutive weeks that reached the goal. The current week counts once it is met."
              : week.met
                ? "This week reached the goal. The next week starts the streak."
                : "No goal weeks in a row yet. Reach the weekly goal to start the streak."}
          </p>
          <Badge tone={week.met ? "ok" : "neutral"}>{week.met ? "goal met this week" : `${km(Math.max(0, week.goal_m - week.distance_m), 1)} to go`}</Badge>
        </section>
      </div>

      <div className="cmd-stats">
        <div className="glass stat-tile">
          <span className="stat-value">{km(overview.month.distance_m, 1)}</span>
          <span className="stat-label">This month ({overview.month.month})</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{overview.month.sessions}</span>
          <span className="stat-label">Sessions this month</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{km(overview.totals.distance_m, 1)}</span>
          <span className="stat-label">All recorded distance</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{Math.round(overview.totals.calories)}</span>
          <span className="stat-label">Calories estimate (kcal)</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{Math.round(overview.totals.elevation_gain_m)} m</span>
          <span className="stat-label">Total climb</span>
        </div>
      </div>
    </>
  );
}

/* ---------------- record panel ---------------- */

function RecordPanel({ onSaved }: { onSaved: (id: string) => Promise<void> }) {
  const toast = useToast();
  const [stage, setStage] = useState<RecordStage>("gps");

  /* GPS state */
  const [activity, setActivity] = useState<Activity>("run");
  const [recording, setRecording] = useState(false);
  const [paused, setPaused] = useState(false);
  const [track, setTrack] = useState<Point[]>([]);
  const [elapsed, setElapsed] = useState(0);
  const [geoError, setGeoError] = useState("");
  const [saving, setSaving] = useState(false);
  const watchId = useRef<number | null>(null);
  const trackRef = useRef<Point[]>([]);
  const startedMs = useRef(0);
  const startedLocal = useRef("");
  const startedDay = useRef("");
  const pauseStart = useRef<number | null>(null);
  const pauseShift = useRef(0);
  const pausedRef = useRef(false);

  const stopWatch = useCallback(() => {
    if (watchId.current !== null && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchId.current);
    }
    watchId.current = null;
  }, []);

  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(() => {
      const now = Date.now();
      const pausedNow = pausedRef.current && pauseStart.current !== null ? now - pauseStart.current : 0;
      setElapsed(Math.max(0, Math.floor((now - startedMs.current - pauseShift.current - pausedNow) / 1000)));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [recording]);

  useEffect(() => () => stopWatch(), [stopWatch]);

  const liveDistance = useMemo(() => routeDistance(track), [track]);

  const currentPace = useMemo(() => {
    if (track.length < 2) return null;
    let index = track.length - 2;
    const last = track[track.length - 1];
    while (index > 0 && last.t !== undefined && track[index].t !== undefined && last.t - track[index].t! < 15000) {
      index -= 1;
    }
    const window = track.slice(index);
    if (window.length < 2) return null;
    const first = window[0];
    const distance = routeDistance(window);
    if (first.t === undefined || last.t === undefined || distance < 12) return null;
    const seconds = (last.t - first.t) / 1000;
    if (seconds <= 0) return null;
    return seconds / (distance / 1000);
  }, [track]);

  function startRecording() {
    if (!("geolocation" in navigator)) {
      setGeoError("This browser does not give GPS location. Add the session with manual entry instead.");
      return;
    }
    setGeoError("");
    trackRef.current = [];
    setTrack([]);
    setElapsed(0);
    setPaused(false);
    pausedRef.current = false;
    pauseStart.current = null;
    pauseShift.current = 0;
    const now = new Date();
    startedMs.current = now.getTime();
    startedLocal.current = localDateTime(now);
    startedDay.current = localDay(now);
    setRecording(true);
    watchId.current = navigator.geolocation.watchPosition(
      (position) => {
        if (pausedRef.current) return;
        const point: Point = {
          lat: Number(position.coords.latitude.toFixed(7)),
          lng: Number(position.coords.longitude.toFixed(7)),
          t: (position.timestamp || Date.now()) - pauseShift.current,
          acc: Number((position.coords.accuracy || 0).toFixed(1)),
        };
        if (position.coords.altitude !== null && position.coords.altitude !== undefined) {
          point.alt = Number(position.coords.altitude.toFixed(1));
        }
        const next = [...trackRef.current, point].slice(-20000);
        trackRef.current = next;
        setTrack(next);
      },
      (error) => {
        const messages: Record<number, string> = {
          1: "Location permission was refused. Allow location for this site, or use manual entry.",
          2: "The phone could not get a GPS fix. Go outside or near a window and try again.",
          3: "GPS timed out while waiting for a fix. Try again.",
        };
        setGeoError(messages[error.code] || error.message || "GPS is unavailable right now.");
      },
      { enableHighAccuracy: true, maximumAge: 0, timeout: 20000 },
    );
  }

  function togglePause() {
    if (paused) {
      if (pauseStart.current !== null) pauseShift.current += Date.now() - pauseStart.current;
      pauseStart.current = null;
      pausedRef.current = false;
      setPaused(false);
    } else {
      pauseStart.current = Date.now();
      pausedRef.current = true;
      setPaused(true);
    }
  }

  function discardRecording() {
    stopWatch();
    setRecording(false);
    setPaused(false);
    pausedRef.current = false;
    trackRef.current = [];
    setTrack([]);
    setElapsed(0);
  }

  async function stopAndSave() {
    if (paused) togglePause();
    const now = Date.now();
    const pausedNow = pausedRef.current && pauseStart.current !== null ? now - pauseStart.current : 0;
    const duration = Math.max(1, Math.floor((now - startedMs.current - pauseShift.current - pausedNow) / 1000));
    const route = trackRef.current;
    stopWatch();
    if (route.length < 2) {
      setGeoError("No GPS route was recorded, so there is nothing to save yet. Keep the screen open until at least two points arrive, or use manual entry.");
      setRecording(false);
      return;
    }
    setSaving(true);
    try {
      const result = await api<{ item: SessionDetail }>("/hub/sport/sessions", {
        method: "POST",
        body: {
          activity,
          date: startedDay.current,
          started_at: startedLocal.current,
          duration_s: duration,
          moving_s: duration,
          route,
          source: "gps",
        },
      });
      toast("success", "Session saved", `${result.item.activity_label} · ${km(result.item.distance_m)} · ${clock(result.item.moving_s)}`);
      discardRecording();
      await onSaved(result.item.id);
    } catch (err) {
      toast("error", "Session not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

  /* Manual form state */
  const [mDate, setMDate] = useState(localDay());
  const [mActivity, setMActivity] = useState<Activity>("run");
  const [mKm, setMKm] = useState("");
  const [mMinutes, setMMinutes] = useState("");
  const [mSeconds, setMSeconds] = useState("");
  const [mElevation, setMElevation] = useState("");
  const [mNotes, setMNotes] = useState("");
  const [mSaving, setMSaving] = useState(false);

  async function saveManual() {
    const distanceKm = Number(mKm);
    const minutes = Number(mMinutes || 0);
    const seconds = Number(mSeconds || 0);
    const duration = Math.round(minutes * 60 + seconds);
    if (!mDate) {
      toast("error", "Not saved", "Pick the date of the session.");
      return;
    }
    if (mActivity !== "gym" && (!Number.isFinite(distanceKm) || distanceKm <= 0)) {
      toast("error", "Not saved", "Enter the distance in kilometres.");
      return;
    }
    if (distanceKm < 0 || !Number.isFinite(distanceKm)) {
      toast("error", "Not saved", "Distance must be a positive number.");
      return;
    }
    if (!Number.isFinite(duration) || duration <= 0) {
      toast("error", "Not saved", "Enter how long the session took.");
      return;
    }
    setMSaving(true);
    try {
      const body: Record<string, unknown> = {
        activity: mActivity,
        date: mDate,
        distance_m: Math.round((Number.isFinite(distanceKm) ? distanceKm : 0) * 1000),
        duration_s: duration,
        notes: mNotes.trim(),
      };
      if (mElevation.trim() !== "" && Number.isFinite(Number(mElevation))) body.elevation_gain_m = Number(mElevation);
      const result = await api<{ item: SessionDetail }>("/hub/sport/sessions", { method: "POST", body });
      toast("success", "Session saved", `${result.item.activity_label} · ${km(result.item.distance_m)} · ${clock(result.item.duration_s)}`);
      setMKm("");
      setMMinutes("");
      setMSeconds("");
      setMElevation("");
      setMNotes("");
      await onSaved(result.item.id);
    } catch (err) {
      toast("error", "Session not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setMSaving(false);
    }
  }

  /* GPX import state */
  const [importActivity, setImportActivity] = useState("");
  const [importing, setImporting] = useState(false);

  async function importGpx(file: File) {
    if (file.size > 5 * 1024 * 1024) {
      toast("error", "GPX not imported", "That file is larger than 5 MB.");
      return;
    }
    setImporting(true);
    try {
      const text = await file.text();
      const result = await api<{ item: SessionDetail }>("/hub/sport/import-gpx", {
        method: "POST",
        body: { gpx: text, activity: importActivity },
      });
      toast("success", "GPX imported", `${result.item.activity_label} · ${km(result.item.distance_m)} · ${result.item.date}`);
      await onSaved(result.item.id);
    } catch (err) {
      toast("error", "GPX not imported", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setImporting(false);
    }
  }

  return (
    <section className="glass panel sport-record stack">
      <div className="card-head">
        <div>
          <span className="label">Record a session</span>
          <h2>How did you move?</h2>
        </div>
        <div className="chip-row" role="tablist" aria-label="Recording method">
          <button role="tab" aria-selected={stage === "gps"} className={`chip ${stage === "gps" ? "active" : ""}`} onClick={() => setStage("gps")}>
            <Icon name="route" size={14} /> GPS run
          </button>
          <button role="tab" aria-selected={stage === "manual"} className={`chip ${stage === "manual" ? "active" : ""}`} onClick={() => setStage("manual")}>
            <Icon name="edit" size={14} /> Manual entry
          </button>
          <button role="tab" aria-selected={stage === "import"} className={`chip ${stage === "import" ? "active" : ""}`} onClick={() => setStage("import")}>
            <Icon name="upload" size={14} /> Import GPX
          </button>
        </div>
      </div>

      {stage === "gps" ? (
        <div className="stack">
          {!recording ? (
            <>
              <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                <span className="tiny faint">Activity</span>
                {ACTIVITIES.map((item) => (
                  <button key={item.id} className={`chip ${activity === item.id ? "active" : ""}`} onClick={() => setActivity(item.id)} aria-pressed={activity === item.id}>
                    {item.label}
                  </button>
                ))}
              </div>
              <p className="small muted">
                The phone's GPS stores every point (latitude, longitude, time, accuracy). Keep this screen open while you move;
                pause removes the stopped time, so pace and splits stay true. Nothing is uploaded.
              </p>
              <div className="row wrap" style={{ gap: 10 }}>
                <button className="btn btn-primary" onClick={startRecording}>
                  <Icon name="play" size={15} /> Start GPS recording
                </button>
                <span className="tiny faint">Needs location permission in the browser.</span>
              </div>
            </>
          ) : (
            <div className="sport-live-grid">
              <div className="sport-live-stack">
                <div className="sport-live-stats">
                  <div className="sport-live-metric">
                    <span className="tiny faint">Distance</span>
                    <strong>{km(liveDistance)}</strong>
                  </div>
                  <div className="sport-live-metric">
                    <span className="tiny faint">Moving time</span>
                    <strong>{clock(elapsed)}</strong>
                  </div>
                  <div className="sport-live-metric">
                    <span className="tiny faint">Current pace</span>
                    <strong>{pace(currentPace)}</strong>
                  </div>
                </div>
                <div className="sport-live-actions">
                  <button className={`btn btn-primary sport-big-btn ${paused ? "" : "warn"}`} onClick={togglePause}>
                    <Icon name={paused ? "play" : "pause"} size={22} />
                    {paused ? "Resume" : "Pause"}
                  </button>
                  <button className="btn sport-big-btn danger" onClick={() => void stopAndSave()} disabled={saving}>
                    {saving ? <Icon name="refresh" size={22} className="spin" /> : <Icon name="stop" size={22} />}
                    Stop &amp; save
                  </button>
                  <button className="btn btn-sm btn-ghost" onClick={discardRecording} disabled={saving}>
                    Discard
                  </button>
                </div>
                <p className="tiny faint">
                  {paused ? "Paused. Points and the timer are held." : `Recording ${ACTIVITIES.find((a) => a.id === activity)?.label ?? activity} · ${track.length} GPS point${track.length === 1 ? "" : "s"}`}
                </p>
              </div>
              <div>
                <RouteMap points={track} live />
                {track.length > 0 ? (
                  <p className="tiny faint" style={{ marginTop: 6 }}>
                    Last accuracy: {track[track.length - 1].acc !== undefined ? `${Math.round(track[track.length - 1].acc ?? 0)} m` : "not reported"}
                  </p>
                ) : null}
              </div>
            </div>
          )}
          {geoError ? <Callout tone="warn" title="GPS note">{geoError}</Callout> : null}
        </div>
      ) : null}

      {stage === "manual" ? (
        <div className="stack">
          <div className="form-grid">
            <div className="field">
              <label htmlFor="sport-date">Date</label>
              <input id="sport-date" type="date" value={mDate} onChange={(event) => setMDate(event.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="sport-activity">Activity</label>
              <select id="sport-activity" value={mActivity} onChange={(event) => setMActivity(event.target.value as Activity)}>
                {ACTIVITIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="sport-km">Distance (km)</label>
              <input id="sport-km" type="number" inputMode="decimal" min={0} step={0.01} placeholder="5.0" value={mKm} onChange={(event) => setMKm(event.target.value)} />
              <span className="hint">Leave 0 for a gym session with no distance.</span>
            </div>
            <div className="field">
              <label>Duration</label>
              <div className="row" style={{ gap: 8 }}>
                <input type="number" inputMode="numeric" min={0} step={1} placeholder="min" aria-label="Duration minutes" value={mMinutes} onChange={(event) => setMMinutes(event.target.value)} style={{ width: 96 }} />
                <span className="tiny faint" style={{ alignSelf: "center" }}>min</span>
                <input type="number" inputMode="numeric" min={0} max={59} step={1} placeholder="sec" aria-label="Duration seconds" value={mSeconds} onChange={(event) => setMSeconds(event.target.value)} style={{ width: 96 }} />
                <span className="tiny faint" style={{ alignSelf: "center" }}>sec</span>
              </div>
            </div>
            <div className="field">
              <label htmlFor="sport-elevation">Elevation gain (m, optional)</label>
              <input id="sport-elevation" type="number" min={0} step={1} placeholder="0" value={mElevation} onChange={(event) => setMElevation(event.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="sport-notes">Notes</label>
              <input id="sport-notes" type="text" maxLength={2000} placeholder="Morning loop, felt strong" value={mNotes} onChange={(event) => setMNotes(event.target.value)} />
            </div>
          </div>
          <div className="row wrap" style={{ gap: 10, alignItems: "center" }}>
            <button className="btn btn-primary" onClick={() => void saveManual()} disabled={mSaving}>
              {mSaving ? <Icon name="refresh" size={15} className="spin" /> : <Icon name="plus" size={15} />} Add session
            </button>
            <span className="tiny faint">A manual session has no route or splits; calories and average pace are calculated from distance, time and activity.</span>
          </div>
        </div>
      ) : null}

      {stage === "import" ? (
        <div className="stack">
          <div className="row wrap" style={{ gap: 12, alignItems: "flex-end" }}>
            <div className="field">
              <label htmlFor="sport-gpx-file">GPX file</label>
              <input
                id="sport-gpx-file"
                type="file"
                accept=".gpx,application/gpx+xml,application/xml,text/xml"
                disabled={importing}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void importGpx(file);
                  event.target.value = "";
                }}
              />
            </div>
            <div className="field">
              <label htmlFor="sport-gpx-activity">Activity</label>
              <select id="sport-gpx-activity" value={importActivity} onChange={(event) => setImportActivity(event.target.value)}>
                <option value="">Detect from GPX</option>
                {ACTIVITIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </div>
            {importing ? <span className="row small muted"><Spinner /> Importing…</span> : null}
          </div>
          <p className="small muted">
            Imports a track exported from Strava, Garmin, Coros or any watch. Distance, moving time, climb and splits come from
            the track's points and timestamps. The date and start time use this device's local time.
          </p>
        </div>
      ) : null}
    </section>
  );
}

/* ---------------- personal records ---------------- */

function RecordsPanel({ records, onOpen }: { records: Overview["records"]; onOpen: (id: string) => void }) {
  const tiles: { key: string; label: string; value: string; detail: string; record: RecordBest | null }[] = [
    {
      key: "longest",
      label: "Longest run",
      value: records.longest_run ? km(records.longest_run.distance_m ?? 0) : "—",
      detail: records.longest_run ? `${records.longest_run.date} · ${clock(records.longest_run.moving_s ?? records.longest_run.duration_s)}` : "No run recorded yet.",
      record: records.longest_run,
    },
    {
      key: "1km",
      label: "Best 1 km",
      value: records.best_1km ? pace(records.best_1km.pace_s) : "—",
      detail: records.best_1km ? `${records.best_1km.date} · ${clock(records.best_1km.duration_s)}` : "Needs a GPS run of at least 1 km.",
      record: records.best_1km,
    },
    {
      key: "5km",
      label: "Best 5 km",
      value: records.best_5km ? clock(records.best_5km.duration_s) : "—",
      detail: records.best_5km ? `${records.best_5km.date} · ${pace(records.best_5km.pace_s)}` : "Needs a GPS run of at least 5 km.",
      record: records.best_5km,
    },
    {
      key: "400m",
      label: "Best 400 m",
      value: records.best_400m ? clock(records.best_400m.duration_s) : "—",
      detail: records.best_400m ? `${records.best_400m.date} · ${pace(records.best_400m.pace_s)}` : "Needs a GPS run of at least 400 m.",
      record: records.best_400m,
    },
  ];
  return (
    <section className="glass panel stack">
      <div className="card-head">
        <div>
          <span className="label">Personal records</span>
          <h2>Best efforts</h2>
        </div>
        <span className="tiny faint">Shown only when a real session earned it.</span>
      </div>
      <div className="sport-record-grid">
        {tiles.map((tile) => (
          <div className={`sport-record-tile ${tile.record ? "" : "empty"}`} key={tile.key}>
            <span className="tiny faint">{tile.label}</span>
            <strong>{tile.value}</strong>
            <span className="tiny faint">{tile.detail}</span>
            {tile.record ? (
              <button className="link-btn tiny" onClick={() => onOpen(tile.record!.session_id)}>
                Open session
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </section>
  );
}

/* ---------------- history ---------------- */

function HistoryPanel({
  overview,
  onOpen,
  onDelete,
}: {
  overview: Overview;
  onOpen: (id: string) => void;
  onDelete: (session: SessionSummary) => void;
}) {
  const [filter, setFilter] = useState<"all" | Activity>("all");
  const sessions = overview.sessions.filter((s) => filter === "all" || s.activity === filter);
  return (
    <section className="glass panel stack">
      <div className="card-head">
        <div>
          <span className="label">History</span>
          <h2>All sessions</h2>
        </div>
        <div className="chip-row" role="group" aria-label="Filter history by activity">
          <button className={`chip ${filter === "all" ? "active" : ""}`} onClick={() => setFilter("all")}>All</button>
          {overview.activities.map((item) => (
            <button key={item.id} className={`chip ${filter === item.id ? "active" : ""}`} onClick={() => setFilter(item.id)}>
              {item.label}
            </button>
          ))}
        </div>
      </div>
      {overview.empty ? (
        <Empty icon="route" title="No sessions yet">
          {overview.empty_hint}
        </Empty>
      ) : !sessions.length ? (
        <Empty icon="route" title={`No ${filter} sessions yet`}>
          Choose “All” or record a {filter} session above.
        </Empty>
      ) : (
        <div className="stack" style={{ gap: 8 }}>
          {sessions.map((session) => (
            <div className="sport-history-row" key={session.id}>
              <button className="sport-history-main" onClick={() => onOpen(session.id)} aria-label={`Open ${session.activity_label} on ${session.date}`}>
                <span className={`sport-history-icon ${session.activity}`}>
                  <Icon name={session.activity === "gym" ? "activity" : "route"} size={17} />
                </span>
                <span className="grow stack" style={{ gap: 2 }}>
                  <strong>
                    {session.activity_label} · {km(session.distance_m)}
                  </strong>
                  <span className="tiny faint">
                    {dayLabel(session.date)} · {clock(session.moving_s)} moving · {pace(session.avg_pace_s)}
                    {session.has_route ? " · route" : " · no route"}
                  </span>
                </span>
                <span className="sport-history-side tiny faint">
                  {session.best_pace_s !== null ? `best ${pace(session.best_pace_s)}` : session.notes || session.source}
                </span>
              </button>
              <button className="icon-btn" aria-label={`Delete ${session.activity_label} on ${session.date}`} onClick={() => onDelete(session)}>
                <Icon name="trash" size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/* ---------------- detail modal ---------------- */

function SplitRows({ splits, unit }: { splits: Split[]; unit: string }) {
  const paces = splits.map((s) => s.pace_s).filter((p): p is number => p !== null && p > 0);
  const fastest = paces.length ? Math.min(...paces) : 0;
  if (!splits.length) {
    return <p className="small muted">No {unit} splits for this session.</p>;
  }
  return (
    <div className="sport-splits">
      {splits.map((split) => {
        const width = split.pace_s && fastest ? Math.max(8, Math.min(100, (fastest / split.pace_s) * 100)) : 0;
        return (
          <div className="sport-split-row" key={`${unit}-${split.index}`}>
            <span className="sport-split-label">
              {unit === "km" ? `${split.index}` : `${split.index}`}
              <small>
                {unit === "km" ? (split.partial ? `${(split.distance_m / 1000).toFixed(2)} km` : "km") : split.partial ? `${Math.round(split.distance_m)} m` : unit}
              </small>
            </span>
            <span className="sport-split-bar" aria-hidden="true">
              <i style={{ width: `${width}%` }} />
            </span>
            <span className="sport-split-value mono">
              {unit === "km" ? pace(split.pace_s) : split.duration_s !== null ? clock(split.duration_s) : "—"}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function SessionDetailModal({
  id,
  onClose,
  onDelete,
}: {
  id: string;
  onClose: () => void;
  onDelete: (session: SessionSummary) => void;
}) {
  const detail = useApi<{ item: SessionDetail }>(`/hub/sport/sessions/${id}`);
  const [splitView, setSplitView] = useState<"km" | "m400" | "m100">("km");
  const session = detail.data?.item;

  return (
    <Modal
      title={session ? `${session.activity_label} · ${km(session.distance_m)}` : "Session"}
      subtitle={session ? `${dayLabel(session.date)} · started ${session.started_at.slice(11, 16)} · ${session.source === "gps" ? "GPS track" : session.source === "gpx" ? "Imported GPX" : "Manual entry"}` : "Loading…"}
      icon="route"
      wide
      onClose={onClose}
      footer={
        session ? (
          <div className="row wrap between" style={{ gap: 8, width: "100%" }}>
            <div className="row wrap" style={{ gap: 8 }}>
              {session.has_route ? (
                <a className="btn btn-sm" href={`/api/v1/hub/sport/sessions/${session.id}/gpx`} download>
                  <Icon name="download" size={14} /> Export GPX
                </a>
              ) : (
                <span className="tiny faint" style={{ alignSelf: "center" }}>GPX export needs a GPS route.</span>
              )}
            </div>
            <button className="btn btn-sm btn-danger" onClick={() => onDelete(session)}>
              <Icon name="trash" size={14} /> Delete
            </button>
          </div>
        ) : null
      }
    >
      {detail.error ? (
        <Callout tone="danger" title="This session could not be read">{detail.error.message}</Callout>
      ) : !session ? (
        <div className="row" style={{ gap: 10, alignItems: "center", padding: 12 }}><Spinner /> <span className="small muted">Loading session…</span></div>
      ) : (
        <div className="stack">
          <div className="sport-detail-stats">
            <div><span className="tiny faint">Distance</span><strong>{km(session.distance_m)}</strong></div>
            <div><span className="tiny faint">Duration</span><strong>{clock(session.duration_s)}</strong></div>
            <div><span className="tiny faint">Moving time</span><strong>{clock(session.moving_s)}</strong></div>
            <div><span className="tiny faint">Average pace</span><strong>{pace(session.avg_pace_s)}</strong></div>
            <div><span className="tiny faint">Best pace</span><strong>{pace(session.best_pace_s)}</strong></div>
            <div><span className="tiny faint">Elevation gain</span><strong>{Math.round(session.elevation_gain_m)} m</strong></div>
            <div><span className="tiny faint">Calories (estimate)</span><strong>{Math.round(session.calories)} kcal</strong></div>
            <div><span className="tiny faint">GPS points</span><strong>{session.route_points}</strong></div>
          </div>

          <RouteMap points={session.route} />

          {session.splits_note ? <p className="small muted">{session.splits_note}</p> : null}

          <div className="stack" style={{ gap: 8 }}>
            <div className="row between wrap" style={{ gap: 8 }}>
              <div>
                <span className="label">Splits</span>
                <h2 style={{ fontSize: ".95rem", marginTop: 2 }}>
                  {splitView === "km" ? "Per kilometre" : splitView === "m400" ? "400 m intervals" : "100 m intervals"}
                </h2>
              </div>
              <div className="chip-row" role="group" aria-label="Split interval">
                <button className={`chip ${splitView === "km" ? "active" : ""}`} onClick={() => setSplitView("km")}>1 km</button>
                <button className={`chip ${splitView === "m400" ? "active" : ""}`} onClick={() => setSplitView("m400")}>400 m</button>
                <button className={`chip ${splitView === "m100" ? "active" : ""}`} onClick={() => setSplitView("m100")}>100 m</button>
              </div>
            </div>
            <SplitRows splits={session.splits[splitView]} unit={splitView === "km" ? "km" : splitView === "m400" ? "400 m" : "100 m"} />
            {session.has_route ? (
              <p className="tiny faint">Pace is read from the track timestamps with stopped time removed. Paused sections are not counted.</p>
            ) : null}
          </div>

          {session.notes ? (
            <div>
              <span className="label">Notes</span>
              <p className="small" style={{ marginTop: 4, whiteSpace: "pre-wrap" }}>{session.notes}</p>
            </div>
          ) : null}
        </div>
      )}
    </Modal>
  );
}
