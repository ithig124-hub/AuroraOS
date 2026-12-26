import { useCallback, useEffect, useMemo, useState } from "react";
import { BrandMark } from "./components/BrandMark";
import { Shell, type PageId } from "./components/Shell";
import { Icon } from "./components/Icon";
import { Home } from "./pages/Home";
import { Start } from "./pages/Start";
import { Storage } from "./pages/Storage";
import { Vault } from "./pages/Vault";
import { Backups } from "./pages/Backups";
import { Apps } from "./pages/Apps";
import { Observatory } from "./pages/Observatory";
import { Nature } from "./pages/Nature";
import { Automation } from "./pages/Automation";
import { Notebook } from "./pages/Notebook";
import { Focus } from "./pages/Focus";
import { Utilities } from "./pages/Utilities";
import { Daily } from "./pages/Daily";
import { Xander } from "./pages/Xander";
import { Settings } from "./pages/Settings";
import { Terminal } from "./pages/Terminal";
import { RemoteAccess } from "./pages/RemoteAccess";
import { Command } from "./pages/Command";
import { Projects } from "./pages/Projects";
import { Tasks } from "./pages/Tasks";
import { Ideas } from "./pages/Ideas";
import { Timeline } from "./pages/Timeline";
import { Ambient } from "./pages/Ambient";
import { Knowledge } from "./pages/Knowledge";
import { Memory } from "./pages/Memory";
import { Workshop } from "./pages/Workshop";
import { Hub } from "./pages/Hub";
import { Network } from "./pages/Network";
import { Engineering, Music, Sports } from "./pages/Rooms";
import { SportsTracker } from "./pages/SportsTracker";
import { Chronicle } from "./pages/Chronicle";
import { GoogleDrive } from "./pages/GoogleDrive";
import { HEAVY_PAGES, MemoryGuardNotice, type MemoryGuardState } from "./components/MemoryGuard";
import { useApi } from "./lib/hooks";
import { Scene } from "./components/Scene";
import { api, ApiError } from "./lib/api";
import { normaliseLook } from "./lib/looks";
import { THEMES, applyTheme, themeFor } from "./lib/themes";
import type { AppStatus, NaturePreferences } from "./lib/types";

const DEFAULT_PREFS: NaturePreferences = {
  theme: "dark",
  look: "odyssey",
  accent: "odyssey",
  wallpaper: "odyssey",
  wallpaper_custom: "",
  glass: 78,
  blur: 40,
  radius: 16,
  motion: true,
  parallax: false,
  font_scale: 100,
  sidebar: "expanded",
  density: "comfortable",
  clock_24h: true,
  screensaver: "off",
  dock: [
    "home", "daily", "start", "vault", "apps", "observatory", "storage",
    "backups", "automation", "notebook", "focus", "utilities", "nature", "settings",
  ],
};

const PAGES = new Set<PageId>([
  "home", "command", "projects", "tasks", "ideas", "timeline", "ambient",
  "engineering", "sports", "music",
  "xander", "start", "vault", "apps", "daily", "observatory", "storage", "backups",
  "automation", "notebook", "focus", "utilities", "nature", "settings",
  "knowledge", "memory", "workshop", "hub", "network", "sporttracker", "chronicle", "gdrive",
  "terminal", "remote-access",
]);

function readHash(): PageId {
  const value = window.location.hash.replace(/^#\/?/, "").split("?")[0] as PageId;
  return PAGES.has(value) ? value : "home";
}

export default function App() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [bootError, setBootError] = useState("");
  const [prefs, setPrefsState] = useState<NaturePreferences>(DEFAULT_PREFS);
  const [page, setPage] = useState<PageId>(readHash);
  const [unread, setUnread] = useState(0);
  // Memory guard: polled lightly; the shell never blocks on it.
  const guard = useApi<MemoryGuardState>("/system/memory-guard", { poll: 30000 });
  const [guardOverride, setGuardOverride] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (guard.data?.level === "normal" || guard.data?.level === "disabled") setGuardOverride(new Set());
  }, [guard.data?.level]);

  const loadStatus = useCallback(async () => {
    try {
      const result = await api<AppStatus>("/status");
      setStatus(result);
      setBootError("");
    } catch (err) {
      setBootError(err instanceof ApiError ? err.message : "Aurora could not be reached.");
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    const onHash = () => setPage(readHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const loadPrefs = useCallback(async () => {
    try {
      const result = await api<{ preferences: NaturePreferences }>("/nature");
      setPrefsState(normaliseLook({ ...DEFAULT_PREFS, ...result.preferences }));
    } catch {
      setPrefsState(DEFAULT_PREFS);
    }
  }, []);

  useEffect(() => {
    if (status) void loadPrefs();
  }, [status, loadPrefs]);

  // The theme owns the palette, photograph and hero treatment; glass, blur,
  // radius, density and motion stay user-controlled on top of it.
  useEffect(() => {
    const root = document.documentElement;
    const theme = themeFor(prefs.look) ?? THEMES[0];
    applyTheme(root, theme, prefs.accent);
    root.dataset.motion = prefs.motion ? "on" : "off";
    root.dataset.density = prefs.density;

    // Uploaded or disabled wallpapers override only the photography.
    if (prefs.wallpaper === "custom" && prefs.wallpaper_custom) {
      root.style.setProperty("--scene-photo", `url("/api/v1/nature/wallpapers/${encodeURIComponent(prefs.wallpaper_custom)}")`);
    } else if (prefs.wallpaper === "none") {
      root.style.setProperty("--scene-photo", "none");
    } else if (themeFor(prefs.wallpaper)) {
      root.style.setProperty("--scene-photo", `url("${themeFor(prefs.wallpaper)!.photo}")`);
    }

    root.style.setProperty("--glass", String(prefs.glass));
    root.style.setProperty("--blur", `${Math.round(prefs.blur * 0.32)}px`);
    root.style.setProperty("--radius", `${prefs.radius}px`);
    root.style.setProperty("--font-scale", String(prefs.font_scale));
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme.colors.bg0);
  }, [prefs]);

  const setPrefs = useCallback(async (values: Partial<NaturePreferences>) => {
    setPrefsState((current) => ({ ...current, ...values }));
    try {
      await api("/nature/preferences", { method: "POST", body: { values } });
    } catch (err) {
      await loadPrefs();
      throw err;
    }
  }, [loadPrefs]);

  const navigate = useCallback((target: PageId) => {
    window.location.hash = `#/${target}`;
    setPage(target);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, []);

  const onNotificationCount = useCallback((count: number) => setUnread(count), []);

  const [idle, setIdle] = useState(false);
  useEffect(() => {
    if (prefs.screensaver === "off") {
      setIdle(false);
      return;
    }
    let last = Date.now();
    const wake = () => {
      last = Date.now();
      setIdle(false);
    };
    const events: (keyof WindowEventMap)[] = ["pointerdown", "pointermove", "keydown", "touchstart", "wheel"];
    events.forEach((name) => window.addEventListener(name, wake, { passive: true }));
    const timer = window.setInterval(() => {
      if (Date.now() - last > 180_000) setIdle(true);
    }, 5000);
    return () => {
      events.forEach((name) => window.removeEventListener(name, wake));
      window.clearInterval(timer);
    };
  }, [prefs.screensaver]);

  const content = useMemo(() => {
    // When RAM is tight, heavy panels stay unloaded and say why.
    const level = guard.data?.level;
    if ((level === "tight" || level === "critical") && guard.data && page in HEAVY_PAGES && !guardOverride.has(page)) {
      return (
        <MemoryGuardNotice
          page={page}
          state={guard.data}
          navigate={navigate}
          onLoadAnyway={level === "tight" ? () => setGuardOverride(new Set([page])) : undefined}
        />
      );
    }
    switch (page) {
      case "command": return <Command navigate={navigate} />;
      case "projects": return <Projects />;
      case "tasks": return <Tasks />;
      case "ideas": return <Ideas />;
      case "timeline": return <Timeline />;
      case "ambient": return <Ambient navigate={navigate} />;
      case "knowledge": return <Knowledge />;
      case "memory": return <Memory />;
      case "workshop": return <Workshop />;
      case "hub": return <Hub />;
      case "network": return <Network />;
      case "chronicle": return <Chronicle />;
      case "gdrive": return <GoogleDrive />;
      case "terminal": return <Terminal />;
      case "remote-access": return <RemoteAccess />;
      case "engineering": return <Engineering navigate={navigate} />;
      case "sports": return <Sports navigate={navigate} />;
      case "sporttracker": return <SportsTracker />;
      case "music": return <Music navigate={navigate} />;
      case "xander": return <Xander />;
      case "start": return <Start />;
      case "vault": return <Vault />;
      case "storage": return <Storage />;
      case "backups": return <Backups />;
      case "apps": return <Apps />;
      case "observatory": return <Observatory />;
      case "automation": return <Automation />;
      case "notebook": return <Notebook />;
      case "focus": return <Focus />;
      case "utilities": return <Utilities />;
      case "daily": return <Daily />;
      case "nature": return <Nature prefs={prefs} onChange={setPrefs} />;
      case "settings": return (
        <Settings
          user={status?.user ?? null}
          status={status}
          prefs={prefs}
          onPrefsChange={setPrefs}
          onPrefs={() => {
            void loadPrefs();
            void loadStatus();
          }}
        />
      );
      default: return (
        <Home
          navigate={navigate}
          user={status?.user ?? null}
          clock24={prefs.clock_24h}
          onNamed={() => void loadStatus()}
        />
      );
    }
  }, [page, prefs, setPrefs, status, navigate, loadPrefs, loadStatus, guard.data, guardOverride]);

  if (!status) {
    return (
      <>
        <Scenery wallpaper={DEFAULT_PREFS.wallpaper} />
        <div className="boot-screen">
          <div className="glass panel stack boot-card">
            <BrandMark size={54} />
            <h1>Waking Aurora</h1>
            {bootError ? (
              <>
                <p className="muted small">{bootError}</p>
                <button className="btn btn-primary" onClick={() => void loadStatus()}>
                  <Icon name="refresh" size={15} /> Try again
                </button>
              </>
            ) : (
              <>
                <p className="muted small">Contacting the local service…</p>
                <span className="boot-pulse" aria-hidden="true" />
              </>
            )}
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <Scenery wallpaper={prefs.wallpaper} custom={prefs.wallpaper_custom} />
      <Shell
        user={status.user}
        prefs={prefs}
        version={status.app.version}
        siteName={status.app.site_name || "Aurora"}
        active={page}
        navigate={navigate}
        onNotificationCount={onNotificationCount}
      >
        {content}
      </Shell>
      {idle ? <Screensaver mode={prefs.screensaver} clock24={prefs.clock_24h} onWake={() => setIdle(false)} /> : null}
      <span hidden aria-live="polite">{unread} unread notifications</span>
    </>
  );
}

function Screensaver({ mode, clock24, onWake }: { mode: string; clock24: boolean; onWake: () => void }) {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className={`screensaver ${mode}`} onPointerDown={onWake} role="presentation">
      {mode === "clock" ? (
        <div className="saver-clock">
          <span className="mono">{now.toLocaleTimeString(undefined, { hour: clock24 ? "2-digit" : "numeric", minute: "2-digit", hour12: !clock24 })}</span>
          <span>{now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</span>
          <small>Click or press any key to return</small>
        </div>
      ) : (
        <span className="saver-hint">Aurora · move to wake</span>
      )}
    </div>
  );
}

function Scenery(_props: { wallpaper: string; custom?: string }) {
  return (
    <div className="scenery" aria-hidden="true">
      <Scene />
    </div>
  );
}
