import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { chime, desktopNotify, requestNotifications } from "../lib/attention";
import { duration } from "../lib/format";
import { useApi } from "../lib/hooks";

type Mode = "focus" | "short-break" | "long-break";

type FocusSession = {
  id: string;
  kind: string;
  planned_min: number;
  minutes: number;
  ended_at: string;
  completed: boolean;
  task: string;
  day: string;
};

type FocusDay = { day: string; focus_minutes: number; breaks_minutes: number; sessions: number; completed: number };

type FocusOverview = {
  today: FocusDay;
  history: FocusDay[];
  sessions: FocusSession[];
  streak_days: number;
  totals: { focus_minutes: number; sessions: number; average_minutes: number; days: number };
};

type SettingsResponse = { values: Record<string, string | number | boolean> };

const MODES: { id: Mode; label: string; setting: string; icon: "sparkles" | "clock" | "moon" }[] = [
  { id: "focus", label: "Focus", setting: "focus.focus_min", icon: "sparkles" },
  { id: "short-break", label: "Short break", setting: "focus.short_min", icon: "clock" },
  { id: "long-break", label: "Long break", setting: "focus.long_min", icon: "moon" },
];

const AMBIENCE = [
  { id: "off", label: "Silence" },
  { id: "rain", label: "Rain" },
  { id: "forest", label: "Forest" },
  { id: "ocean", label: "Ocean" },
  { id: "wind", label: "Wind" },
  { id: "night", label: "Night" },
];

/* ------------------------------------------------------------------ *
 * Ambience, synthesised rather than downloaded
 * ------------------------------------------------------------------ */

const NOISE_SHAPE: Record<string, { filter: BiquadFilterType; frequency: number; q: number; sway: number; swing: number }> = {
  rain: { filter: "bandpass", frequency: 2400, q: 0.5, sway: 0, swing: 0 },
  forest: { filter: "bandpass", frequency: 900, q: 1.1, sway: 0.09, swing: 0.25 },
  ocean: { filter: "lowpass", frequency: 720, q: 0.7, sway: 0.08, swing: 0.7 },
  wind: { filter: "lowpass", frequency: 430, q: 0.6, sway: 0.06, swing: 0.55 },
  night: { filter: "lowpass", frequency: 320, q: 0.8, sway: 0.04, swing: 0.2 },
};

function useAmbience(kind: string, volume: number) {
  const context = useRef<AudioContext | null>(null);
  const master = useRef<GainNode | null>(null);

  useEffect(() => {
    if (kind === "off") return;
    const shape = NOISE_SHAPE[kind];
    const AudioContextClass = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!shape || !AudioContextClass) return;

    const audio = new AudioContextClass();
    context.current = audio;

    // Two seconds of white noise, looped. A buffer is used rather than a live
    // random generator so the sound costs almost nothing while it plays.
    const frames = audio.sampleRate * 2;
    const buffer = audio.createBuffer(1, frames, audio.sampleRate);
    const data = buffer.getChannelData(0);
    for (let index = 0; index < frames; index += 1) data[index] = Math.random() * 2 - 1;

    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.loop = true;

    const filter = audio.createBiquadFilter();
    filter.type = shape.filter;
    filter.frequency.value = shape.frequency;
    filter.Q.value = shape.q;

    const gain = audio.createGain();
    gain.gain.value = 0.0001;
    gain.gain.exponentialRampToValueAtTime(Math.max(0.0001, volume / 100), audio.currentTime + 1.2);
    master.current = gain;

    source.connect(filter).connect(gain).connect(audio.destination);
    source.start();

    let lfo: OscillatorNode | null = null;
    if (shape.sway > 0) {
      lfo = audio.createOscillator();
      const depth = audio.createGain();
      lfo.frequency.value = shape.sway;
      depth.gain.value = shape.swing * 0.4;
      lfo.connect(depth).connect(gain.gain);
      lfo.start();
    }

    return () => {
      try {
        source.stop();
        lfo?.stop();
      } catch {
        /* already stopped */
      }
      void audio.close();
      context.current = null;
      master.current = null;
    };
    // Volume is deliberately not a dependency: it is applied to the running
    // graph below, so moving the slider does not restart the sound.
  }, [kind]);

  useEffect(() => {
    const gain = master.current;
    const audio = context.current;
    if (!gain || !audio) return;
    gain.gain.cancelScheduledValues(audio.currentTime);
    gain.gain.setTargetAtTime(Math.max(0.0001, volume / 100), audio.currentTime, 0.15);
  }, [volume]);
}

/* ------------------------------------------------------------------ *
 * Page
 * ------------------------------------------------------------------ */

export function Focus() {
  const toast = useToast();
  const overview = useApi<FocusOverview>("/focus?days=14");
  const settings = useApi<SettingsResponse>("/settings");
  const values = settings.data?.values ?? {};

  const presets = useMemo(
    () => ({
      focus: Number(values["focus.focus_min"] ?? 25),
      "short-break": Number(values["focus.short_min"] ?? 5),
      "long-break": Number(values["focus.long_min"] ?? 15),
    }),
    [values],
  );
  const goal = Number(values["focus.daily_goal"] ?? 4);
  const ambient = String(values["focus.ambient"] ?? "off");

  const [mode, setMode] = useState<Mode>("focus");
  const [minutes, setMinutes] = useState(presets.focus);
  const [remaining, setRemaining] = useState(presets.focus * 60_000);
  const [running, setRunning] = useState(false);
  const [task, setTask] = useState("");
  const [volume, setVolume] = useState(45);
  const [clearing, setClearing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState({ focus: presets.focus, short: presets["short-break"], long: presets["long-break"], goal });

  const endsAt = useRef(0);
  const startedAt = useRef("");
  const finished = useRef(false);

  useAmbience(running ? ambient : "off", volume);

  // Presets arrive after the first render; adopt them until the timer is used.
  useEffect(() => {
    setMinutes(presets[mode]);
    setRemaining(presets[mode] * 60_000);
  }, [presets, mode]);

  useEffect(() => {
    setDraft({ focus: presets.focus, short: presets["short-break"], long: presets["long-break"], goal });
  }, [presets, goal]);

  const record = useCallback(
    async (completed: boolean, spent: number) => {
      setBusy(true);
      try {
        await api("/focus/sessions", {
          method: "POST",
          body: {
            kind: mode,
            minutes: Math.max(0, Math.round(spent)),
            planned_min: minutes,
            completed,
            task,
            started_at: startedAt.current,
          },
        });
        await overview.reload(true);
      } catch (error) {
        toast("error", "The session was not saved", error instanceof ApiError ? error.message : "Unexpected error.");
      } finally {
        setBusy(false);
      }
    },
    [mode, minutes, task, overview, toast],
  );

  // The deadline is wall-clock, so a sleeping tab or a slow frame cannot make
  // the session shorter than it was.
  useEffect(() => {
    if (!running) return;
    const tick = () => {
      const left = endsAt.current - Date.now();
      if (left > 0) {
        setRemaining(left);
        return;
      }
      setRemaining(0);
      setRunning(false);
      if (finished.current) return;
      finished.current = true;
      chime(mode === "focus" ? "done" : "rest");
      const title = mode === "focus" ? "Focus session complete" : "Break over";
      const body = mode === "focus" ? `${minutes} minutes of focus done. Stand up and stretch.` : "Ready for the next session?";
      desktopNotify(title, body);
      toast("success", title, body);
      void record(true, minutes);
    };
    tick();
    const timer = window.setInterval(tick, 500);
    return () => window.clearInterval(timer);
  }, [running, mode, minutes, record, toast]);

  async function start() {
    await requestNotifications();
    finished.current = false;
    startedAt.current = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
    endsAt.current = Date.now() + remaining;
    setRunning(true);
  }

  function pause() {
    setRemaining(Math.max(0, endsAt.current - Date.now()));
    setRunning(false);
  }

  function reset() {
    // Resetting ends the run. Minutes already worked are recorded once, as an
    // unfinished session, so pausing and resuming later cannot double-count.
    const spent = (total - remaining) / 60_000;
    if (spent >= 1) void record(false, spent);
    setRunning(false);
    finished.current = false;
    setRemaining(total);
  }

  async function save() {
    try {
      await api("/settings", {
        method: "PATCH",
        body: {
          values: {
            "focus.focus_min": draft.focus,
            "focus.short_min": draft.short,
            "focus.long_min": draft.long,
            "focus.daily_goal": draft.goal,
          },
        },
      });
      await settings.reload(true);
      toast("success", "Presets saved");
    } catch (error) {
      toast("error", "Presets not saved", error instanceof ApiError ? error.message : "Unexpected error.");
    }
  }

  async function setAmbient(kind: string) {
    try {
      await api("/settings", { method: "PATCH", body: { values: { "focus.ambient": kind } } });
      await settings.reload(true);
    } catch (error) {
      toast("error", "That sound is not available", error instanceof ApiError ? error.message : "Unexpected error.");
    }
  }

  async function clearHistory() {
    try {
      await api("/focus/clear", { method: "POST" });
      setClearing(false);
      await overview.reload(true);
      toast("success", "Focus history cleared");
    } catch (error) {
      toast("error", "History not cleared", error instanceof ApiError ? error.message : "Unexpected error.");
    }
  }

  const total = minutes * 60_000;
  const progress = total > 0 ? ((total - remaining) / total) * 100 : 0;
  const today = overview.data?.today;
  const completedToday = today?.completed ?? 0;
  const history = useMemo(() => {
    const byDay = new Map((overview.data?.history ?? []).map((row) => [row.day, row]));
    const rows: { day: string; minutes: number; goal: number }[] = [];
    for (let offset = 6; offset >= 0; offset -= 1) {
      const date = new Date();
      date.setDate(date.getDate() - offset);
      const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
      rows.push({ day: key, minutes: byDay.get(key)?.focus_minutes ?? 0, goal });
    }
    return rows;
  }, [overview.data, goal]);
  const best = Math.max(...history.map((row) => row.minutes), 1);
  const modeLabel = MODES.find((entry) => entry.id === mode)?.label ?? "Focus";

  return (
    <div className="page focus-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal · Focus</p>
          <h1>Focus Mode</h1>
          <p>One session at a time, with the breaks in between. The timer runs here; the history is kept on this device.</p>
        </div>
        <div className="page-actions">
          <Badge tone={overview.data?.streak_days ? "accent" : "neutral"}>
            {overview.data?.streak_days ? `${overview.data.streak_days}-day streak` : "no streak yet"}
          </Badge>
        </div>
      </div>

      {overview.error ? (
        <Callout tone="warn" title="The focus history is unavailable">
          {overview.error.message}
        </Callout>
      ) : null}

      <section className="focus-hero glass panel">
        <div className="focus-ring">
          <svg viewBox="0 0 168 168" width="168" height="168" aria-hidden="true">
            <circle className="focus-track" cx="84" cy="84" r="76" />
            <circle
              className="focus-progress"
              cx="84"
              cy="84"
              r="76"
              strokeDasharray={2 * Math.PI * 76}
              strokeDashoffset={2 * Math.PI * 76 * (1 - Math.min(100, Math.max(0, progress)) / 100)}
            />
          </svg>
          <div className="focus-clock mono" aria-live="off">
            {`${String(Math.floor(remaining / 60_000)).padStart(2, "0")}:${String(Math.floor((remaining % 60_000) / 1000)).padStart(2, "0")}`}
          </div>
        </div>

        <div className="focus-controls">
          <div className="chip-row">
            {MODES.map((entry) => (
              <button
                key={entry.id}
                className={`chip ${mode === entry.id ? "active" : ""}`}
                onClick={() => setMode(entry.id)}
                aria-pressed={mode === entry.id}
                disabled={running}
              >
                <Icon name={entry.icon} size={14} /> {entry.label}
              </button>
            ))}
          </div>

          <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
            <label className="field" style={{ maxWidth: 130 }}>
              <span>Minutes</span>
              <input
                type="number"
                min={1}
                max={120}
                value={minutes}
                disabled={running}
                onChange={(event) => {
                  const next = Math.max(1, Math.min(120, Number(event.target.value) || 1));
                  setMinutes(next);
                  setRemaining(next * 60_000);
                }}
              />
            </label>
            <label className="field grow" style={{ minWidth: 160 }}>
              <span>What are you working on?</span>
              <input
                value={task}
                maxLength={120}
                placeholder={mode === "focus" ? "Optional, e.g. wiring the drives" : "Optional"}
                onChange={(event) => setTask(event.target.value)}
              />
            </label>
          </div>

          <div className="row wrap" style={{ gap: 8 }}>
            {running ? (
              <button className="btn btn-primary" onClick={pause}>
                <Icon name="stop" size={15} /> Pause
              </button>
            ) : (
              <button className="btn btn-primary" onClick={() => void start()}>
                <Icon name="play" size={15} /> Start {modeLabel.toLowerCase()}
              </button>
            )}
            <button className="btn" onClick={reset} disabled={!running && remaining === total}>
              <Icon name="refresh" size={15} /> Reset
            </button>
            {busy ? <span className="tiny faint"><Spinner size={13} /> saving</span> : null}
          </div>

          <div className="row wrap" style={{ gap: 8, alignItems: "center", marginTop: 4 }}>
            <Icon name={ambient === "off" ? "music" : "music"} size={15} />
            <select value={ambient} onChange={(event) => void setAmbient(event.target.value)} aria-label="Ambient sound">
              {AMBIENCE.map((entry) => (
                <option key={entry.id} value={entry.id}>{entry.label}</option>
              ))}
            </select>
            <input
              type="range"
              min={0}
              max={100}
              value={volume}
              onChange={(event) => setVolume(Number(event.target.value))}
              aria-label="Ambient volume"
              style={{ maxWidth: 140 }}
            />
            <span className="tiny faint">Plays only while the timer runs.</span>
          </div>
        </div>
      </section>

      <div className="focus-grid">
        <section className="glass panel">
          <div className="card-head">
            <div>
              <span className="label">Today</span>
              <h2>{completedToday} of {goal} sessions</h2>
            </div>
            <Badge tone={today?.focus_minutes ? "ok" : "neutral"} dot>
              {today?.focus_minutes ? duration(today.focus_minutes * 60) : "not started"}
            </Badge>
          </div>
          <Bar value={goal ? Math.min(100, (completedToday / goal) * 100) : 0} label="Daily session goal" />
          <dl className="kv" style={{ marginTop: 12 }}>
            <div><dt>Focus today</dt><dd className="mono">{today?.focus_minutes ?? 0} min</dd></div>
            <div><dt>Break today</dt><dd className="mono">{today?.breaks_minutes ?? 0} min</dd></div>
            <div><dt>Last 14 days</dt><dd className="mono">{overview.data?.totals.focus_minutes ?? 0} min</dd></div>
            <div><dt>Average session</dt><dd className="mono">{overview.data?.totals.average_minutes ?? 0} min</dd></div>
          </dl>

          <div className="focus-bars" aria-label="Focus minutes over the last seven days">
            {history.map((row) => (
              <div key={row.day} className="focus-bar" title={`${row.day}: ${row.minutes} minutes`}>
                <span className="focus-bar-track">
                  <i style={{ height: `${Math.max(4, (row.minutes / best) * 100)}%` }} />
                </span>
                <span className="tiny faint">{new Date(`${row.day}T12:00:00`).toLocaleDateString(undefined, { weekday: "narrow" })}</span>
              </div>
            ))}
          </div>
        </section>

        <section className="glass panel">
          <div className="card-head">
            <div>
              <span className="label">Presets</span>
              <h2>The lengths you like</h2>
            </div>
            <button className="link-btn" onClick={() => void save()}>Save</button>
          </div>
          <div className="preset-grid">
            <label className="field">
              <span>Focus</span>
              <input type="number" min={1} max={120} value={draft.focus} onChange={(event) => setDraft({ ...draft, focus: Number(event.target.value) || 1 })} />
            </label>
            <label className="field">
              <span>Short break</span>
              <input type="number" min={1} max={30} value={draft.short} onChange={(event) => setDraft({ ...draft, short: Number(event.target.value) || 1 })} />
            </label>
            <label className="field">
              <span>Long break</span>
              <input type="number" min={1} max={60} value={draft.long} onChange={(event) => setDraft({ ...draft, long: Number(event.target.value) || 1 })} />
            </label>
            <label className="field">
              <span>Daily goal</span>
              <input type="number" min={1} max={24} value={draft.goal} onChange={(event) => setDraft({ ...draft, goal: Number(event.target.value) || 1 })} />
            </label>
          </div>
          <p className="tiny faint">
            A pause records the minutes you actually worked, marked unfinished, so a session that ends early is never counted as a completed one.
          </p>
        </section>
      </div>

      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">History</span>
            <h2>Recent sessions</h2>
          </div>
          <button className="link-btn" onClick={() => setClearing(true)} disabled={!overview.data?.sessions.length}>
            Clear history
          </button>
        </div>
        {!overview.data?.sessions.length ? (
          <Empty icon="timer" title="No sessions yet">
            Start a focus session and it will be listed here, with how long it was planned and how long it lasted.
          </Empty>
        ) : (
          <div className="list">
            {overview.data.sessions.map((session) => (
              <div key={session.id} className="list-item">
                <span className="ico" style={{ color: session.completed ? "var(--accent)" : "var(--warn)" }}>
                  <Icon name={session.kind === "focus" ? "sparkles" : "clock"} size={15} />
                </span>
                <div className="meta grow">
                  <strong>
                    {session.kind === "focus" ? "Focus" : session.kind === "short-break" ? "Short break" : "Long break"}
                    {session.task ? ` · ${session.task}` : ""}
                  </strong>
                  <span>
                    {session.minutes} of {session.planned_min} min · {session.completed ? "completed" : "stopped early"} ·{" "}
                    {new Date(session.ended_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}
                  </span>
                </div>
                <span className="tiny faint">{session.day}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      {clearing ? (
        <Modal
          title="Clear the focus history?"
          subtitle="Every session recorded on this device will be removed."
          icon="trash"
          onClose={() => setClearing(false)}
          footer={
            <>
              <button className="btn" onClick={() => setClearing(false)}>Keep it</button>
              <button className="btn btn-danger" onClick={() => void clearHistory()}>
                <Icon name="trash" size={15} /> Clear everything
              </button>
            </>
          }
        >
          <p className="small muted">
            This cannot be undone. Notebook pages, settings and files are not affected; only the recorded focus sessions are deleted.
          </p>
        </Modal>
      ) : null}
    </div>
  );
}
