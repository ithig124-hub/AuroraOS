import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge, Callout, Modal, useToast } from "../components/ui";
import { PageFrame } from "../components/records";
import { Icon } from "../components/Icon";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";

type QuickAction = {
  id: string;
  label: string;
  command: string;
  confirm: boolean;
  enabled: boolean;
  note: string;
};

type BootstrapState = {
  state: "idle" | "starting" | "running" | "finished" | "failed" | string;
  source?: string;
  url?: string;
  admin_user?: string;
  started_at?: string;
  finished_at?: string;
  started_by?: string;
  exit_code?: number;
  error?: string;
  pid?: number;
  step?: string;
  output?: string;
  prompts_answered?: number;
};

type PreflightCheck = {
  id: string;
  label: string;
  status: "ok" | "fail" | "info" | "warn" | string;
  detail: string;
  fix?: string;
};

type Preflight = {
  ok: boolean;
  checks: PreflightCheck[];
  state: BootstrapState;
  log: string;
  commands: string[];
  ssh_note: string;
};

type RemoteVerify = {
  ok: boolean;
  url: string;
  status_code?: number;
  server_id?: string;
  attempts: number;
  elapsed_seconds: number;
  message: string;
};

type RemoteSetupStatus = {
  command: string;
  available: boolean;
  url: string;
  enabled: boolean;
  configured: boolean;
  disabled: boolean;
  note: string;
};

type TerminalStatus = {
  available: boolean;
  reason?: string;
  version: string;
  installed_version: string;
  hostname: string;
  user: string;
  home: string;
  shell: string;
  remote: boolean;
  auth: string;
  limits: {
    idle_seconds: number;
    max_session_seconds: number;
    command_timeout_seconds: number;
    update_timeout_seconds: number;
    max_output_bytes: number;
    max_session_output_bytes: number;
    max_command_chars: number;
    max_concurrent_sessions: number;
  };
  active_sessions: number;
  privileged: {
    configured: boolean;
    ready: boolean;
    helper_version?: string;
    reason?: string;
    fix?: string;
    detail?: string;
  };
  sudo_update_ready: boolean;
  one_time_setup_needed: boolean;
  aurora_update_present: boolean;
  deploy_script_present: boolean;
  admin_users: string[];
  quick: QuickAction[];
  bootstrap: { url: string; commands: string[]; note: string };
  bootstrap_state: BootstrapState;
  remote_setup: RemoteSetupStatus;
};

type Hello = {
  type: string;
  session?: string;
  user?: string;
  hostname?: string;
  home?: string;
  remote?: boolean;
  lifetime_seconds?: number;
  idle_seconds?: number;
};

type PendingConfirm = { command: string; reason: string };
type AdminPrompt = { command: string; message: string };
type Connection = "connecting" | "open" | "closed" | "expired";

const MAX_DISPLAY_CHARS = 180_000;
const DEFAULT_BRIDGE_URL = "https://aurora-home.dualcore-connect.workers.dev";

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through */
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.focus();
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function Terminal() {
  const toast = useToast();
  const status = useApi<TerminalStatus>("/terminal");
  const [conn, setConn] = useState<Connection>("connecting");
  const [output, setOutput] = useState("");
  const [command, setCommand] = useState("");
  const [history, setHistory] = useState<string[]>([]);
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [running, setRunning] = useState(false);
  const [current, setCurrent] = useState<{ command: string; kind: string } | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm | null>(null);
  const [adminPrompt, setAdminPrompt] = useState<AdminPrompt | null>(null);
  const [adminUser, setAdminUser] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [hello, setHello] = useState<Hello | null>(null);
  const [copied, setCopied] = useState("");
  const [bootstrapUser, setBootstrapUser] = useState("");
  const [bootstrapPassword, setBootstrapPassword] = useState("");
  const [bootstrapBusy, setBootstrapBusy] = useState(false);
  const [bootstrapError, setBootstrapError] = useState("");
  const [bootstrapPolling, setBootstrapPolling] = useState(false);
  const [bootstrapState, setBootstrapState] = useState<BootstrapState | null>(null);
  const [bootstrapLog, setBootstrapLog] = useState("");
  const [preflight, setPreflight] = useState<Preflight | null>(null);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const [preflightError, setPreflightError] = useState("");
  const [bridgeUrl, setBridgeUrl] = useState(DEFAULT_BRIDGE_URL);
  const [bridgeKey, setBridgeKey] = useState("");
  const [bridgeBusy, setBridgeBusy] = useState(false);
  const [bridgeError, setBridgeError] = useState("");
  const [bridgeResult, setBridgeResult] = useState<RemoteVerify | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const outputRef = useRef<HTMLPreElement | null>(null);
  const stoppedRef = useRef(false);
  const reconnectTimer = useRef<number | null>(null);
  const idRef = useRef(0);
  const runningRef = useRef(false);
  const bootstrapRef = useRef(false);

  const append = useCallback((text: string) => {
    if (!text) return;
    setOutput((previous) => {
      const next = previous + text;
      return next.length > MAX_DISPLAY_CHARS ? next.slice(-MAX_DISPLAY_CHARS) : next;
    });
  }, []);

  useEffect(() => {
    runningRef.current = running;
  }, [running]);
  useEffect(() => {
    bootstrapRef.current = bootstrapPolling;
  }, [bootstrapPolling]);

  useEffect(() => {
    if (outputRef.current) outputRef.current.scrollTop = outputRef.current.scrollHeight;
  }, [output]);

  useEffect(() => {
    const saved = status.data?.remote_setup?.url;
    if (saved) setBridgeUrl(saved);
  }, [status.data?.remote_setup?.url]);

  useEffect(() => {
    const users = status.data?.admin_users ?? [];
    if (users.length && !bootstrapUser) setBootstrapUser(users[0]);
    if (users.length && !adminUser) setAdminUser(users[0]);
    if (status.data?.bootstrap_state) {
      setBootstrapState(status.data.bootstrap_state);
      const state = status.data.bootstrap_state.state;
      if (state === "running" || state === "starting") setBootstrapPolling(true);
    }
  }, [status.data?.admin_users, status.data?.bootstrap_state, bootstrapUser, adminUser]);

  const connect = useCallback(() => {
    if (stoppedRef.current) return;
    if (reconnectTimer.current) {
      window.clearTimeout(reconnectTimer.current);
      reconnectTimer.current = null;
    }
    const old = wsRef.current;
    if (old && (old.readyState === WebSocket.OPEN || old.readyState === WebSocket.CONNECTING)) return;
    setConn("connecting");
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/api/v1/terminal/ws`);
    wsRef.current = socket;
    socket.onopen = () => {
      setConn("open");
      void status.reload(true);
    };
    socket.onmessage = (event) => {
      let message: Record<string, unknown>;
      try {
        message = JSON.parse(String(event.data)) as Record<string, unknown>;
      } catch {
        return;
      }
      const type = String(message.type || "");
      if (type === "hello") {
        setHello(message as unknown as Hello);
      } else if (type === "output") {
        append(String(message.data || ""));
      } else if (type === "started") {
        setRunning(true);
        setCurrent({ command: String(message.command || ""), kind: String(message.kind || "shell") });
      } else if (type === "exit") {
        setRunning(false);
        const code = Number(message.code ?? 0);
        const parts = [`exit ${code}`];
        if (typeof message.duration_ms === "number") parts.push(formatDuration(message.duration_ms));
        if (message.truncated) parts.push("output stopped at the limit");
        if (message.timed_out) parts.push("timed out");
        append(`\n[${parts.join(" · ")}]\n`);
        setCurrent(null);
        void status.reload(true);
      } else if (type === "confirm_required") {
        setRunning(false);
        setPendingConfirm({
          command: String(message.command || ""),
          reason: String(message.reason || "Confirm this action."),
        });
      } else if (type === "need_admin") {
        setRunning(false);
        setAdminPrompt({
          command: String(message.command || ""),
          message: String(message.message || "Enter the Pi administrator username and password."),
        });
        const users = status.data?.admin_users ?? [];
        if (!adminUser && users.length) setAdminUser(users[0]);
        setAdminPassword("");
      } else if (type === "bootstrap_started") {
        setRunning(false);
        setBootstrapPolling(true);
        setBootstrapState({ state: "running", admin_user: String(bootstrapUser || adminUser || "") });
        setBootstrapLog("");
        append(`\n${String(message.message || "One-time setup started.")}\n`);
      } else if (type === "error") {
        setRunning(false);
        append(`\n[blocked] ${String(message.message || "The command was refused.")}\n`);
      } else if (type === "info") {
        append(`\n${String(message.message || "")}\n`);
      } else if (type === "closed") {
        append(`\n${String(message.message || "The terminal session closed.")}\n`);
        if (String(message.code || "") === "session_expired") setConn("expired");
      }
    };
    socket.onclose = () => {
      if (wsRef.current === socket) wsRef.current = null;
      if (stoppedRef.current) return;
      setRunning(false);
      setConn((previous) => (previous === "expired" ? previous : "closed"));
      if (!bootstrapRef.current) {
        reconnectTimer.current = window.setTimeout(() => connect(), 2000);
      }
    };
    socket.onerror = () => {
      /* onclose handles reconnection */
    };
  }, [append, status, adminUser, bootstrapUser]);

  useEffect(() => {
    stoppedRef.current = false;
    connect();
    return () => {
      stoppedRef.current = true;
      if (reconnectTimer.current) window.clearTimeout(reconnectTimer.current);
      wsRef.current?.close();
    };
    // Connect once when the page opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Load the saved setup output whenever the page opens on a finished or
  // failed attempt, so the failure card never hides the real output.
  useEffect(() => {
    const current = bootstrapState;
    if (!current || current.state === "idle") return;
    let cancelled = false;
    const load = async () => {
      try {
        const result = await api<{ log: string; state: BootstrapState }>("/terminal/bootstrap/log");
        if (cancelled) return;
        if (result.log) setBootstrapLog(result.log);
        if (result.state && result.state.state && result.state.state !== "idle") {
          setBootstrapState((previous) => (previous && previous.state === result.state.state ? { ...previous, ...result.state } : previous));
        }
      } catch {
        /* The API may be restarting; the running poll below retries. */
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
    // Only reload when the attempt or its final state changes, not on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bootstrapState?.state, bootstrapState?.finished_at, bootstrapState?.started_at]);

  const checkSetup = useCallback(async () => {
    setPreflightBusy(true);
    setPreflightError("");
    try {
      const user = bootstrapUser.trim();
      const result = await api<Preflight>(`/terminal/bootstrap/preflight${user ? `?user=${encodeURIComponent(user)}` : ""}`);
      setPreflight(result);
      if (result.log) setBootstrapLog(result.log);
    } catch (err) {
      setPreflightError(err instanceof ApiError ? err.message : "The setup check could not run.");
    } finally {
      setPreflightBusy(false);
    }
  }, [bootstrapUser]);

  const saveBridge = useCallback(async () => {
    const url = bridgeUrl.trim() || DEFAULT_BRIDGE_URL;
    setBridgeBusy(true);
    setBridgeError("");
    setBridgeResult(null);
    try {
      let key = bridgeKey.trim();
      if (!key) {
        const existing = await api<{ key?: string; has_credentials?: boolean }>("/remote-access");
        key = (existing.key || "").trim();
      }
      if (!key) {
        setBridgeError("Paste the bridge key first.");
        return;
      }
      const saved = await api<{ url: string; apply?: { ok: boolean; message?: string; available?: boolean } }>("/remote-access/configure", {
        method: "POST",
        body: { url, key, confirm: true },
      });
      if (saved.apply && saved.apply.ok === false) {
        setBridgeError(saved.apply.message || "The tunnel helper did not finish. Update Aurora first, then try again.");
        return;
      }
      setBridgeKey("");
      append(`\nRemote access saved for ${saved.url}. Waiting for the https link to answer through Cloudflare...\n`);
      const verified = await api<RemoteVerify>("/remote-access/verify", { method: "POST", body: { wait: 60 } });
      setBridgeResult(verified);
      if (verified.ok) {
        toast("success", "Remote access is live", verified.url || saved.url);
        setBridgeUrl(verified.url || saved.url);
      } else {
        toast("error", "Saved, but the https link did not answer yet", verified.message || "Run sudo aurora-remote-setup in the terminal below.");
      }
      void status.reload(true);
    } catch (err) {
      setBridgeError(err instanceof ApiError ? err.message : "The remote access setup could not finish.");
    } finally {
      setBridgeBusy(false);
    }
  }, [bridgeUrl, bridgeKey, append, status, toast]);

  const verifyBridge = useCallback(async () => {
    setBridgeBusy(true);
    setBridgeError("");
    setBridgeResult(null);
    try {
      const verified = await api<RemoteVerify>("/remote-access/verify", { method: "POST", body: { wait: 45 } });
      setBridgeResult(verified);
      if (verified.ok) {
        toast("success", "Remote access is live", verified.url);
      } else {
        toast("error", "The https link did not answer yet", verified.message || "Run sudo aurora-remote-setup in the terminal below.");
      }
      void status.reload(true);
    } catch (err) {
      setBridgeError(err instanceof ApiError ? err.message : "The https link check could not finish.");
    } finally {
      setBridgeBusy(false);
    }
  }, [status, toast]);

  // The one-time setup restarts Aurora. Poll the state and log while it runs;
  // a failed request simply means the API is restarting.
  useEffect(() => {
    if (!bootstrapPolling) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const next = await api<TerminalStatus>("/terminal");
        if (cancelled) return;
        status.setData(next);
        setBootstrapState(next.bootstrap_state);
        try {
          const log = await api<{ log: string }>("/terminal/bootstrap/log");
          if (!cancelled) setBootstrapLog(log.log);
        } catch {
          /* the API may be between restart and ready */
        }
        if (next.bootstrap_state.state === "finished" || next.bootstrap_state.state === "failed") {
          setBootstrapPolling(false);
          if (next.bootstrap_state.state === "finished") {
            toast("success", "One-time setup finished", "The helper, sudo rules and update commands are installed.");
          } else {
            toast("error", "One-time setup failed", next.bootstrap_state.error || "Read the log below.");
          }
        }
      } catch {
        /* Aurora is restarting; keep polling. */
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 1500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [bootstrapPolling, status, toast]);

  useEffect(() => {
    if (!bootstrapPolling && conn !== "open") {
      // After an update restart, reconnect once the API is back.
      const timer = window.setTimeout(() => connect(), 2500);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [bootstrapPolling, conn, connect]);

  const sendJson = useCallback((payload: Record<string, unknown>) => {
    const socket = wsRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      append("\n[The terminal is not connected. Press Reconnect.]\n");
      return false;
    }
    socket.send(JSON.stringify(payload));
    return true;
  }, [append]);

  const runCommand = useCallback(
    (text: string, options: { confirm?: boolean; adminUser?: string; adminPassword?: string } = {}) => {
      const value = text.trim();
      if (!value) return;
      append(`\n$ ${value}\n`);
      const payload: Record<string, unknown> = {
        type: "run",
        id: `c${++idRef.current}`,
        command: value,
        confirm: options.confirm === true,
      };
      if (options.adminUser) payload.admin_user = options.adminUser;
      if (options.adminPassword) payload.admin_password = options.adminPassword;
      if (sendJson(payload)) {
        setRunning(true);
        setHistory((previous) => [...previous.filter((item) => item !== value).slice(-49), value]);
        setHistoryIndex(-1);
      }
    },
    [append, sendJson],
  );

  const submit = useCallback(() => {
    const value = command.trim();
    if (!value || running || conn !== "open") return;
    setCommand("");
    runCommand(value);
  }, [command, running, conn, runCommand]);

  const stop = useCallback(() => {
    sendJson({ type: "stop" });
  }, [sendJson]);

  const quickAction = useCallback(
    (action: QuickAction) => {
      if (!action.enabled || running || conn !== "open") return;
      if (action.confirm) {
        setPendingConfirm({ command: action.command, reason: action.note || "Confirm this action." });
      } else {
        runCommand(action.command);
      }
    },
    [running, conn, runCommand],
  );

  const confirmRun = useCallback(() => {
    if (!pendingConfirm) return;
    const target = pendingConfirm;
    setPendingConfirm(null);
    runCommand(target.command, { confirm: true });
  }, [pendingConfirm, runCommand]);

  const confirmAdminRun = useCallback(() => {
    if (!adminPrompt) return;
    if (!adminUser.trim() || !adminPassword) {
      append("\n[Type the Pi username and password.]\n");
      return;
    }
    const target = adminPrompt;
    const user = adminUser.trim();
    const password = adminPassword;
    setAdminPassword("");
    setAdminPrompt(null);
    append(`\n$ ${target.command}\n`);
    if (
      sendJson({
        type: "run",
        id: `c${++idRef.current}`,
        command: target.command,
        confirm: true,
        admin_user: user,
        admin_password: password,
      })
    ) {
      setRunning(true);
    }
  }, [adminPrompt, adminUser, adminPassword, append, sendJson]);

  const startBootstrap = useCallback(async () => {
    const user = bootstrapUser.trim();
    const password = bootstrapPassword;
    setBootstrapError("");
    if (!user || !password) {
      setBootstrapError("Type your Pi login name and password first.");
      return;
    }
    setBootstrapBusy(true);
    try {
      await api("/terminal/bootstrap", {
        method: "POST",
        body: {
          confirm: true,
          admin_user: user,
          admin_password: password,
          url: status.data?.bootstrap.url || "",
        },
      });
      setBootstrapPassword("");
      setBootstrapState({ state: "running", admin_user: user });
      setBootstrapLog("");
      setBootstrapPolling(true);
      append("\nOne-time setup started. Aurora will restart and this page will reconnect by itself.\n");
    } catch (err) {
      setBootstrapError(err instanceof ApiError ? err.message : "The one-time setup could not be started.");
    } finally {
      setBootstrapBusy(false);
    }
  }, [bootstrapUser, bootstrapPassword, status.data?.bootstrap.url, append]);

  const copy = useCallback(
    async (text: string, label: string) => {
      const ok = await copyText(text);
      setCopied(ok ? label : "");
      if (ok) window.setTimeout(() => setCopied(""), 1800);
      else toast("error", "Copy failed", "Select the text and copy it by hand.");
    },
    [toast],
  );

  const account = hello?.user || status.data?.user || "aurora";
  const host = hello?.hostname || status.data?.hostname || "this Pi";
  const connectionTone = conn === "open" ? "ok" : conn === "connecting" ? "warn" : "danger";
  const connectionLabel =
    conn === "open" ? "Connected" : conn === "connecting" ? "Connecting…" : conn === "expired" ? "Session expired" : "Disconnected";
  const setupNeeded = status.data?.one_time_setup_needed !== false;
  const bootstrapCommands = status.data?.bootstrap.commands ?? [];
  const guardedInput = status.data?.limits.max_command_chars ?? 4096;

  const title = useMemo(() => `Terminal · ${account}@${host}`, [account, host]);

  if (status.error && !status.data) {
    return (
      <PageFrame eyebrow="System" title="Terminal" lede="A real shell on the Pi from this browser.">
        <Callout tone="danger" title="Terminal is not available">
          {status.error.message}
        </Callout>
      </PageFrame>
    );
  }

  return (
    <PageFrame
      eyebrow="System"
      title="Terminal"
      lede={`A real shell on the Pi, running as ${account}. Use it for checks and for sudo aurora-update without a keyboard on the Pi. Aurora's login and remote key protect it.`}
      badge={status.data ? `Aurora ${status.data.installed_version}` : undefined}
    >
      {status.data?.available === false ? (
        <Callout tone="danger" title="Terminal is not available">
          {status.data.reason || "The terminal could not start."}
        </Callout>
      ) : null}

      {status.data && setupNeeded ? (
        <section className="glass panel terminal-setup">
          <div className="card-head">
            <div>
              <div className="label">One-time setup</div>
              <h2>Finish the 1.0.13 to {status.data.installed_version} helper install</h2>
            </div>
            <Badge tone="warn" dot>
              Needed once
            </Badge>
          </div>
          <Callout tone="warn" title="This Pi still has the old helper or sudo rule">
            <span>
              Update Centre could install the app files, but the helper, systemd units and sudo rule need root once.
              Enter your normal Pi login account and password below. Aurora uses them only for this setup, does not
              save them, and runs only the Aurora updater script.
            </span>
            {status.data.privileged?.reason ? (
              <span className="tiny faint" style={{ display: "block", marginTop: 6 }}>
                {status.data.privileged.reason}
              </span>
            ) : null}
          </Callout>
          <div className="terminal-setup-grid">
            <label className="field">
              <span>Pi login name</span>
              <input
                value={bootstrapUser}
                list="terminal-admin-users"
                autoComplete="username"
                placeholder="orangepi"
                onChange={(event) => setBootstrapUser(event.target.value)}
              />
              <datalist id="terminal-admin-users">
                {(status.data.admin_users ?? []).map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>
            </label>
            <label className="field">
              <span>Pi login password</span>
              <input
                type="password"
                value={bootstrapPassword}
                autoComplete="current-password"
                placeholder="Not saved"
                onChange={(event) => setBootstrapPassword(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void startBootstrap();
                }}
              />
            </label>
            <button
              className="btn btn-primary"
              onClick={() => void startBootstrap()}
              disabled={bootstrapBusy || bootstrapPolling || !bootstrapUser.trim() || !bootstrapPassword}
            >
              <Icon name={bootstrapBusy || bootstrapPolling ? "refresh" : "download"} size={14} className={bootstrapBusy || bootstrapPolling ? "spin" : undefined} />
              {bootstrapPolling ? "Running setup…" : "Download and run one-time setup"}
            </button>
          </div>
          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
            <button className="btn btn-sm" onClick={() => void checkSetup()} disabled={preflightBusy || bootstrapPolling}>
              <Icon name={preflightBusy ? "refresh" : "terminal"} size={13} className={preflightBusy ? "spin" : undefined} />
              {preflightBusy ? "Checking…" : "Check setup (no password)"}
            </button>
            <span className="tiny faint">Shows what is missing and the last setup output. It changes nothing.</span>
          </div>
          {preflightError ? <p className="terminal-error">{preflightError}</p> : null}
          {preflight ? (
            <div className="terminal-preflight" aria-label="One-time setup check">
              <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                <Badge tone={preflight.ok ? "ok" : "danger"} dot>
                  {preflight.ok ? "No blocking problem found" : "A check needs attention"}
                </Badge>
                <span className="tiny faint">{preflight.ssh_note}</span>
              </div>
              <div className="terminal-preflight-list">
                {preflight.checks.map((check) => (
                  <div className="terminal-preflight-item" key={check.id}>
                    <Badge tone={check.status === "ok" ? "ok" : check.status === "fail" ? "danger" : "warn"}>
                      {check.status === "ok" ? "OK" : check.status === "fail" ? "Fix" : "Note"}
                    </Badge>
                    <div>
                      <strong className="small">{check.label}</strong>
                      <div className="small muted">{check.detail}</div>
                      {check.fix ? <div className="small terminal-preflight-fix">{check.fix}</div> : null}
                    </div>
                  </div>
                ))}
              </div>
              {preflight.state?.error ? (
                <p className="small terminal-error">Last result: {preflight.state.error}</p>
              ) : null}
              {preflight.state?.step ? <p className="tiny faint">Last step: {preflight.state.step}</p> : null}
              {preflight.log ? (
                <pre className="terminal-output terminal-bootstrap-log" aria-label="Last one-time setup output">
                  {preflight.log}
                </pre>
              ) : null}
            </div>
          ) : null}
          {bootstrapError ? <p className="terminal-error">{bootstrapError}</p> : null}
          <div className="terminal-commands">
            <span className="tiny faint">Or paste these two commands in the terminal below. The second command asks for the Pi login above:</span>
            {bootstrapCommands.map((line) => (
              <div className="terminal-command-line" key={line}>
                <code className="mono small">{line}</code>
                <button className="btn btn-sm" onClick={() => void copy(line, line)}>
                  <Icon name="save" size={13} /> {copied === line ? "Copied" : "Copy"}
                </button>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {status.data && !setupNeeded ? (
        <Callout title="Full updates are ready">
          <span>
            {status.data.privileged?.helper_version ? `Helper ${status.data.privileged.helper_version}` : "The helper"} and the narrow sudo rule are installed.
            Use the update buttons below, or type <code className="mono small">sudo aurora-update</code>. Update Centre can also install the full update.
          </span>
        </Callout>
      ) : null}

      {status.data ? (
        <section className="glass panel terminal-remote-setup">
          <div className="card-head">
            <div>
              <div className="label">Remote access</div>
              <h2>Cloudflare bridge one-time setup</h2>
            </div>
            <Badge
              tone={status.data.remote_setup.enabled ? "ok" : status.data.remote_setup.disabled ? "warn" : "neutral"}
              dot
            >
              {status.data.remote_setup.enabled ? "On" : status.data.remote_setup.disabled ? "Off" : "Not set up"}
            </Badge>
          </div>
          <Callout tone={status.data.remote_setup.enabled ? "info" : "warn"} title={status.data.remote_setup.enabled ? "The Cloudflare bridge is on" : "Reach Aurora and Chronicle away from home"}>
            <span>{status.data.remote_setup.note}</span>
            {status.data.remote_setup.url ? (
              <span className="small" style={{ display: "block", marginTop: 6 }}>
                https link: <code className="mono small">{status.data.remote_setup.url}</code>
              </span>
            ) : null}
          </Callout>
          <div className="terminal-setup-grid">
            <label className="field">
              <span>Bridge address (https)</span>
              <input
                className="mono"
                value={bridgeUrl}
                placeholder={DEFAULT_BRIDGE_URL}
                autoCapitalize="off"
                autoCorrect="off"
                autoComplete="off"
                spellCheck={false}
                onChange={(event) => setBridgeUrl(event.target.value)}
              />
            </label>
            <label className="field">
              <span>Bridge key</span>
              <input
                className="mono"
                type="password"
                value={bridgeKey}
                placeholder={status.data.remote_setup.configured ? "Saved on this Pi (leave blank to keep)" : "Paste the bridge key"}
                autoCapitalize="off"
                autoCorrect="off"
                autoComplete="off"
                spellCheck={false}
                onChange={(event) => setBridgeKey(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void saveBridge();
                }}
              />
            </label>
            <button
              className="btn btn-primary"
              onClick={() => void saveBridge()}
              disabled={bridgeBusy || !status.data.remote_setup.available || (!bridgeKey.trim() && !status.data.remote_setup.configured)}
            >
              <Icon name={bridgeBusy ? "refresh" : "cloud"} size={14} className={bridgeBusy ? "spin" : undefined} />
              {bridgeBusy ? "Setting up…" : "Save key and set up"}
            </button>
          </div>
          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
            <button
              className="btn btn-sm"
              onClick={() => void verifyBridge()}
              disabled={bridgeBusy || !status.data.remote_setup.configured}
            >
              <Icon name="link" size={13} /> Check https link
            </button>
            <span className="tiny faint">
              Or type <code className="mono small">{status.data.remote_setup.command}</code> in the terminal below.
            </span>
            <button
              className="btn btn-sm"
              onClick={() => void copy(status.data?.remote_setup.command || "", "remote-command")}
            >
              <Icon name="save" size={13} /> {copied === "remote-command" ? "Copied" : "Copy"}
            </button>
          </div>
          {!status.data.remote_setup.available ? (
            <p className="small terminal-error">
              The remote access setup command is not installed yet. Update Aurora first, then reload this page.
            </p>
          ) : null}
          {bridgeError ? <p className="terminal-error">{bridgeError}</p> : null}
          {bridgeResult ? (
            bridgeResult.ok ? (
              <Callout title="The https link is live">
                <span>
                  Open <a href={bridgeResult.url} target="_blank" rel="noreferrer">{bridgeResult.url}</a> on mobile data and enter the bridge key once.
                  Chronicle uses the same address and key.
                </span>
              </Callout>
            ) : (
              <Callout tone="warn" title="Saved, but the https link did not answer yet">
                <span>
                  {bridgeResult.message || "The tunnel may still be starting."} Run{" "}
                  <code className="mono small">{status.data.remote_setup.command}</code> in the terminal below to see the result.
                </span>
              </Callout>
            )
          ) : null}
        </section>
      ) : null}

      {bootstrapState && bootstrapState.state !== "idle" ? (
        <section className="glass panel terminal-bootstrap-status">
          <div className="card-head">
            <div>
              <div className="label">One-time setup output</div>
              <h2>
                {bootstrapState.state === "finished"
                  ? "Setup finished"
                  : bootstrapState.state === "failed"
                    ? "Setup failed"
                    : "Setup is running"}
              </h2>
            </div>
            <Badge tone={bootstrapState.state === "finished" ? "ok" : bootstrapState.state === "failed" ? "danger" : "warn"} dot>
              {bootstrapState.state}
            </Badge>
          </div>
          {bootstrapState.state === "running" || bootstrapState.state === "starting" ? (
            <p className="small muted">
              Aurora restarts during the install. Keep this page open; it reconnects by itself. Do not close the browser tab.
            </p>
          ) : null}
          {bootstrapState.state === "finished" ? (
            <Callout title="The helper, sudo rule and update commands are installed">
              <span>Update Centre and <code className="mono small">sudo aurora-update</code> can now do full updates.</span>
            </Callout>
          ) : null}
          {bootstrapState.state === "failed" ? (
            <Callout tone="danger" title="The one-time setup did not finish">
              <span>{bootstrapState.error || "Read the log below for the last step."}</span>
              {bootstrapState.step ? (
                <span className="small" style={{ display: "block", marginTop: 6 }}>
                  Last step: {bootstrapState.step}
                </span>
              ) : null}
              <span className="small" style={{ display: "block", marginTop: 6 }}>
                If it keeps failing, run these two commands over SSH on the Pi with an account that can use sudo:
              </span>
              <span className="terminal-commands" style={{ marginTop: 6 }}>
                {bootstrapCommands.map((line) => (
                  <span className="terminal-command-line" key={`fail-${line}`}>
                    <code className="mono small">{line}</code>
                    <button className="btn btn-sm" onClick={() => void copy(line, `fail-${line}`)}>
                      <Icon name="save" size={13} /> {copied === `fail-${line}` ? "Copied" : "Copy"}
                    </button>
                  </span>
                ))}
              </span>
            </Callout>
          ) : null}
          {bootstrapState.state === "failed" && bootstrapState.output && !bootstrapLog ? (
            <pre className="terminal-output terminal-bootstrap-log" aria-label="One-time setup output">
              {bootstrapState.output}
            </pre>
          ) : (
            <pre className="terminal-output terminal-bootstrap-log" aria-label="One-time setup output">
              {bootstrapLog ||
                (bootstrapState.state === "running" || bootstrapState.state === "starting"
                  ? "Waiting for output…"
                  : bootstrapState.state === "failed"
                    ? "No output was saved for this attempt. Press Check setup (no password) above to see what is missing."
                    : "No output was recorded.")}
            </pre>
          )}
        </section>
      ) : null}

      <section className="glass panel terminal-panel">
        <div className="terminal-head">
          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
            <Badge tone={connectionTone} dot>
              {connectionLabel}
            </Badge>
            <span className="mono small">{title}</span>
            {current ? <span className="tiny faint">Running: {current.command}</span> : null}
            {hello?.remote || status.data?.remote ? <Badge tone="info">Remote key checked</Badge> : null}
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            {running ? (
              <button className="btn btn-sm btn-danger" onClick={stop}>
                <Icon name="stop" size={13} /> Stop
              </button>
            ) : null}
            <button className="btn btn-sm" onClick={() => setOutput("")} disabled={!output}>
              Clear
            </button>
            <button className="btn btn-sm" onClick={() => connect()} disabled={conn === "open" || conn === "connecting"}>
              <Icon name="refresh" size={13} /> Reconnect
            </button>
          </div>
        </div>

        <div className="terminal-quick" aria-label="Update actions">
          {(status.data?.quick ?? []).map((action) => (
            <button
              key={action.id}
              className={`btn btn-sm ${action.id === "full" ? "btn-primary" : ""}`}
              title={action.note}
              disabled={!action.enabled || running || conn !== "open"}
              onClick={() => quickAction(action)}
            >
              <Icon name={action.id === "full" ? "download" : action.id === "script-check" ? "terminal" : "refresh"} size={13} />
              {action.label}
            </button>
          ))}
        </div>

        <pre className="terminal-output" ref={outputRef} aria-label="Terminal output" tabIndex={0}>
          {output || "Aurora terminal ready. Type a command, or use an update button above.\r\n"}
        </pre>

        <form
          className="terminal-input-row"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <span className="terminal-prompt" aria-hidden="true">
            $
          </span>
          <input
            aria-label="Terminal command"
            className="mono"
            value={command}
            maxLength={guardedInput}
            placeholder={running ? "A command is running…" : "Type a command, for example: sudo aurora-update"}
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            autoComplete="off"
            disabled={conn !== "open"}
            onKeyDown={(event) => {
              if (event.key === "ArrowUp") {
                event.preventDefault();
                if (!history.length) return;
                const next = historyIndex < 0 ? history.length - 1 : Math.max(0, historyIndex - 1);
                setHistoryIndex(next);
                setCommand(history[next] ?? "");
              } else if (event.key === "ArrowDown") {
                event.preventDefault();
                if (historyIndex < 0) return;
                const next = historyIndex + 1;
                if (next >= history.length) {
                  setHistoryIndex(-1);
                  setCommand("");
                } else {
                  setHistoryIndex(next);
                  setCommand(history[next] ?? "");
                }
              }
            }}
            onChange={(event) => setCommand(event.target.value)}
          />
          <button className="btn btn-primary btn-sm" type="submit" disabled={conn !== "open" || running || !command.trim()}>
            <Icon name="play" size={13} /> Run
          </button>
        </form>

        <p className="tiny faint terminal-note">
          Runs as {account} on {host}, never as root. Only <code className="mono">sudo aurora-update</code>, <code className="mono">sudo bash /tmp/aurora-update</code> (one-time setup) and the update script check are allowed through sudo. Dangerous commands ask first. Sessions end after{" "}
          {Math.round((status.data?.limits.idle_seconds ?? 600) / 60)} minutes idle or {Math.round((status.data?.limits.max_session_seconds ?? 7200) / 3600)} hours. Every command is written to the audit log with your address and the result.
        </p>
      </section>

      {pendingConfirm ? (
        <Modal
          title="Confirm command"
          subtitle="This action can change or delete data."
          icon="alert"
          onClose={() => setPendingConfirm(null)}
          footer={
            <>
              <button className="btn btn-ghost" onClick={() => setPendingConfirm(null)}>
                Cancel
              </button>
              <button className="btn btn-danger" onClick={confirmRun}>
                Run command
              </button>
            </>
          }
        >
          <p className="small" style={{ marginBottom: 10 }}>{pendingConfirm.reason}</p>
          <pre className="terminal-confirm-command mono small">{pendingConfirm.command}</pre>
        </Modal>
      ) : null}

      {adminPrompt ? (
        <Modal
          title="Pi administrator login"
          subtitle="Used once for the one-time setup. Aurora does not save it."
          icon="terminal"
          onClose={() => {
            setAdminPrompt(null);
            setAdminPassword("");
          }}
          footer={
            <>
              <button
                className="btn btn-ghost"
                onClick={() => {
                  setAdminPrompt(null);
                  setAdminPassword("");
                }}
              >
                Cancel
              </button>
              <button className="btn btn-primary" onClick={confirmAdminRun} disabled={!adminUser.trim() || !adminPassword}>
                Run setup
              </button>
            </>
          }
        >
          <p className="small" style={{ marginBottom: 10 }}>{adminPrompt.message}</p>
          <pre className="terminal-confirm-command mono small">{adminPrompt.command}</pre>
          <div className="form-grid" style={{ marginTop: 12 }}>
            <label className="field">
              <span>Pi login name</span>
              <input
                value={adminUser}
                list="terminal-admin-users"
                autoComplete="username"
                onChange={(event) => setAdminUser(event.target.value)}
              />
            </label>
            <label className="field">
              <span>Pi login password</span>
              <input
                type="password"
                value={adminPassword}
                autoComplete="current-password"
                onChange={(event) => setAdminPassword(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") confirmAdminRun();
                }}
              />
            </label>
          </div>
        </Modal>
      ) : null}
    </PageFrame>
  );
}
