import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Callout, Empty, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Diagnostics, XanderAction } from "../lib/types";

type Message = {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
};

type Briefing = {
  text: string;
  facts: string[];
  attention: string[];
  generated_at: string;
};

type Navigation = { id: string; label: string };

type XanderData = {
  ready: boolean;
  local: boolean;
  model: string;
  endpoint: string;
  messages: Message[];
  briefing: Briefing;
  limits: { message: number; stored: number };
  persona: string;
  actions: XanderAction[];
  capabilities: {
    voice: boolean;
    navigation: Navigation[];
    action_kinds: string[];
    action_ttl: number;
    diagnostics: boolean;
  };
};

type TurnResult = {
  reply: string;
  messages: Message[];
  navigation: Navigation | null;
  action: XanderAction | null;
  diagnostics: Diagnostics | null;
};

type ModelStatus = {
  reachable: boolean | null;
  reason: string;
  advice: string;
  models: string[];
  endpoint: string;
  configured_model: string;
  local: boolean;
  source: string;
  local_enabled: boolean;
  local_url: string;
  local_model: string;
  checked_at: string;
};

/* What Aurora can install for itself, as the board reports it. */
type LocalState = {
  catalog: { key: string; label: string; bytes: number; note: string }[];
  state: { phase: string; message: string; bytes: number; total: number; error: string; model: string };
  model: { key: string; installed: boolean; file: string; size: number };
  binary: { installed: boolean; path: string };
  server: { running: boolean; pid: number | null; port: number | null; url: string; reason: string };
  platform: { system: string; machine: string; prebuilt: boolean };
  disk: { free: number };
};

/* A minimal shape for the browser's speech recognition, so the page needs no
   extra package and no @types entry. Firefox without it simply shows no mic. */
type SpeechResult = { isFinal: boolean; 0: { transcript: string } };
type SpeechEvent = { resultIndex: number; results: { length: number; [index: number]: SpeechResult } };
type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start: () => void;
  stop: () => void;
  onresult: ((event: SpeechEvent) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
};

const PROMPTS = [
  "What is happening on this server right now?",
  "Which drive needs attention, and why?",
  "What should I back up first?",
  "Is anything failing that I should fix today?",
];

const LOCAL_PROMPTS = ["Remind me to stretch in 2 hours", "Take me to Storage", "What's wrong?"];

export function Xander() {
  const toast = useToast();
  const state = useApi<XanderData>("/xander");
  const [messages, setMessages] = useState<Message[]>([]);
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [actions, setActions] = useState<XanderAction[]>([]);
  const [navigation, setNavigation] = useState<Navigation | null>(null);
  const [savedHref, setSavedHref] = useState("");
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null);
  const [diagnosing, setDiagnosing] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const recognition = useRef<SpeechRecognitionLike | null>(null);
  const log = useRef<HTMLDivElement>(null);
  const data = state.data;
  const model = useApi<ModelStatus>("/xander/model");
  const [modelDraft, setModelDraft] = useState({ endpoint: "", name: "", enabled: false });
  const [savingModel, setSavingModel] = useState(false);
  const [probing, setProbing] = useState(false);
  const local = useApi<LocalState>("/xander/local", { poll: 3000 });
  const [localBusy, setLocalBusy] = useState("");
  const [confirmingModel, setConfirmingModel] = useState(false);

  useEffect(() => {
    if (!model.data) return;
    setModelDraft({
      endpoint: model.data.local_url,
      name: model.data.local_model || model.data.models[0] || "",
      enabled: model.data.local_enabled,
    });
  }, [model.data]);

  useEffect(() => {
    if (!data) return;
    setMessages(data.messages);
    setBriefing(data.briefing);
    setActions(data.actions ?? []);
  }, [data]);

  useEffect(() => {
    const node = log.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages, sending]);

  useEffect(
    () => () => {
      recognition.current?.stop();
    },
    [],
  );

  async function refreshBriefing() {
    setRefreshing(true);
    try {
      setBriefing(await api<Briefing>("/xander/briefing"));
    } catch (err) {
      toast("error", "Briefing unavailable", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setRefreshing(false);
    }
  }

  async function runDiagnostics() {
    setDiagnosing(true);
    try {
      setDiagnostics(await api<Diagnostics>("/xander/diagnostics"));
    } catch (err) {
      toast("error", "Diagnostics unavailable", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setDiagnosing(false);
    }
  }

  const startVoice = useCallback(() => {
    const source = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const Speech = source.SpeechRecognition ?? source.webkitSpeechRecognition;
    if (!Speech) {
      setVoiceError("This browser has no speech recognition. Chrome and Edge do; nothing is sent anywhere if you type instead.");
      return;
    }
    setVoiceError("");
    const engine = new Speech();
    engine.lang = navigator.language || "en-GB";
    engine.continuous = false;
    engine.interimResults = true;
    let finalText = "";
    engine.onresult = (event) => {
      let text = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (result) text += result[0].transcript;
      }
      finalText = text.trim();
      setDraft(finalText);
    };
    engine.onerror = () => setVoiceError("The microphone could not be heard. Nothing was sent.");
    engine.onend = () => {
      setListening(false);
      recognition.current = null;
    };
    recognition.current = engine;
    setListening(true);
    try {
      engine.start();
    } catch {
      setListening(false);
      setVoiceError("The microphone could not start. Check the browser's permission for this page.");
    }
  }, []);

  function stopVoice() {
    recognition.current?.stop();
    setListening(false);
  }

  async function confirmAction(action: XanderAction) {
    try {
      const result = await api<{ action: XanderAction; result: { href?: string } }>(
        `/xander/actions/${action.id}/confirm`,
        { method: "POST" },
      );
      setActions((current) => current.filter((item) => item.id !== action.id));
      if (result.result?.href) setSavedHref(result.result.href);
      toast("success", "Done", action.summary);
      void state.reload(true);
    } catch (err) {
      toast("error", "Not carried out", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function cancelAction(action: XanderAction) {
    try {
      await api(`/xander/actions/${action.id}/cancel`, { method: "POST" });
      setActions((current) => current.filter((item) => item.id !== action.id));
      toast("info", "Proposal cancelled", "Nothing was written.");
    } catch (err) {
      toast("error", "Could not cancel", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function send(text: string) {
    const value = text.trim();
    if (!value || sending) return;
    setSending(true);
    setError("");
    setDraft("");
    setNavigation(null);
    setSavedHref("");
    if (listening) stopVoice();
    const optimistic: Message = {
      id: -Date.now(),
      role: "user",
      content: value,
      created_at: new Date().toISOString(),
    };
    setMessages((current) => [...current, optimistic]);
    try {
      const result = await api<TurnResult>("/xander/messages", {
        method: "POST",
        body: { message: value },
      });
      setMessages(result.messages);
      setNavigation(result.navigation);
      if (result.action) setActions((current) => [result.action as XanderAction, ...current]);
      if (result.diagnostics) setDiagnostics(result.diagnostics);
    } catch (err) {
      setMessages((current) => current.filter((item) => item.id !== optimistic.id));
      setDraft(value);
      setError(err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSending(false);
    }
  }

  async function clearLog() {
    try {
      await api("/xander/messages", { method: "DELETE" });
      setMessages([]);
      setActions([]);
      setError("");
      toast("success", "Conversation cleared", "Only the local transcript was removed.");
    } catch (err) {
      toast("error", "Could not clear", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  const localPhase = local.data?.state.phase ?? "idle";
  const installing = ["downloading", "downloading_binary", "unpacking", "checking", "starting"].includes(
    localPhase,
  );
  const progress =
    local.data && local.data.state.total > 0
      ? Math.min(100, Math.round((local.data.state.bytes / local.data.state.total) * 100))
      : 0;

  async function installLocalModel(key: string) {
    setLocalBusy("install");
    try {
      await api("/xander/local/install", { method: "POST", body: { model: key } });
      toast("info", "Download started", "Aurora fetches the model into its own folder; progress shows here.");
      void local.reload(true);
    } catch (err) {
      toast("error", "Could not start the download", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setLocalBusy("");
    }
  }

  async function controlLocal(action: "start" | "stop") {
    setLocalBusy(action);
    try {
      await api(`/xander/local/${action}`, { method: "POST" });
      toast(
        "success",
        action === "start" ? "Model server started" : "Model server stopped",
        action === "start" ? "Xander will answer locally from this endpoint." : "The model file stays on disk.",
      );
      void local.reload(true);
      void model.reload(true);
    } catch (err) {
      toast("error", "That did not work", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setLocalBusy("");
    }
  }

  async function removeLocalModel() {
    setLocalBusy("remove");
    setConfirmingModel(false);
    try {
      await api("/xander/local/model", { method: "DELETE" });
      toast("success", "Model removed", "Only the downloaded model file was deleted.");
      void local.reload(true);
      void model.reload(true);
    } catch (err) {
      toast("error", "Could not remove the model", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setLocalBusy("");
    }
  }

  async function saveModel() {
    setSavingModel(true);
    try {
      await api("/settings", {
        method: "PATCH",
        body: {
          values: {
            "xander.local_enabled": modelDraft.enabled,
            "xander.local_url": modelDraft.endpoint.trim(),
            "xander.local_model": modelDraft.name.trim(),
          },
        },
      });
      toast(
        "success",
        "Model saved",
        modelDraft.enabled
          ? "Xander will use this endpoint for new replies."
          : "Xander falls back to the environment configuration.",
      );
      await Promise.all([model.reload(true), state.reload(true)]);
    } catch (err) {
      toast("error", "Not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSavingModel(false);
    }
  }

  async function probeModel() {
    setProbing(true);
    try {
      await model.reload();
    } finally {
      setProbing(false);
    }
  }

  const voiceSupported = Boolean(
    (window as unknown as { SpeechRecognition?: unknown; webkitSpeechRecognition?: unknown }).SpeechRecognition ||
      (window as unknown as { webkitSpeechRecognition?: unknown }).webkitSpeechRecognition,
  );

  return (
    <div className="page xander-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>Xander</h1>
          <p className="page-lede">
            Aurora's assistant. It reads the server's own state, explains what it means, and can propose a note,
            task, idea or reminder — every proposal waits for your confirmation before it is written.
          </p>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <Badge tone={data?.ready ? "ok" : "warn"} dot>
            {data?.ready ? (data.local ? `local · ${data.model}` : data.model) : "no model"}
          </Badge>
          {messages.length ? (
            <button className="btn btn-sm btn-ghost" onClick={() => void clearLog()}>
              <Icon name="trash" size={13} /> Clear
            </button>
          ) : null}
        </div>
      </div>

      {state.error ? (
        <Callout tone="danger" title="Xander is not reachable">
          {state.error.message}
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-sm" onClick={() => void state.reload()}>
              <Icon name="refresh" size={14} /> Retry
            </button>
          </div>
        </Callout>
      ) : null}

      <section className="glass panel xander-briefing">
        <div className="card-head">
          <div>
            <span className="label">Briefing</span>
            <h2>At a glance</h2>
          </div>
          <div className="row" style={{ gap: 6 }}>
            <button className="link-btn" onClick={() => void runDiagnostics()} disabled={diagnosing}>
              {diagnosing ? "checking…" : "Diagnose"}
            </button>
            <button className="link-btn" onClick={() => void refreshBriefing()} disabled={refreshing}>
              {refreshing ? "reading…" : "Refresh"}
            </button>
          </div>
        </div>
        <p className="xander-briefing-text">{briefing?.text ?? "Reading the system…"}</p>
        {briefing?.facts.length ? (
          <div className="row wrap" style={{ gap: 6 }}>
            {briefing.facts.map((fact) => (
              <Badge key={fact}>{fact}</Badge>
            ))}
          </div>
        ) : null}
        {briefing?.attention.length ? (
          <div className="xander-attention">
            {briefing.attention.map((item) => (
              <p className="small" key={item}>
                <Icon name="alert" size={14} /> {item}
              </p>
            ))}
          </div>
        ) : null}
        <p className="tiny faint">
          Assembled from live metrics, storage state, notifications and the audit log
          {briefing ? ` · ${relative(briefing.generated_at)}` : ""}. No model involved.
        </p>
      </section>

      {diagnostics ? (
        <section className="glass panel xander-diag">
          <div className="card-head">
            <div>
              <span className="label">Diagnostics</span>
              <h2>In plain language</h2>
            </div>
            <button className="icon-btn" onClick={() => setDiagnostics(null)} aria-label="Close diagnostics">
              <Icon name="x" size={16} />
            </button>
          </div>
          <p className="small">{diagnostics.summary}</p>
          <div className="diag-list">
            {diagnostics.items.map((item) => (
              <div className={`diag-item ${item.level}`} key={`${item.level}-${item.title}`}>
                <Badge
                  tone={
                    item.level === "ok"
                      ? "ok"
                      : item.level === "danger"
                        ? "danger"
                        : item.level === "warn"
                          ? "warn"
                          : "info"
                  }
                >
                  {item.level}
                </Badge>
                <div className="grow">
                  <strong>{item.title}</strong>
                  <p className="small muted">{item.detail}</p>
                </div>
                {item.page ? (
                  <button
                    className="btn btn-sm btn-ghost"
                    onClick={() => {
                      window.location.hash = `#/${item.page}`;
                    }}
                  >
                    Open
                  </button>
                ) : null}
              </div>
            ))}
          </div>
          <p className="tiny faint">
            Read from {diagnostics.sources.join(", ")} at {relative(diagnostics.checked_at)}. Nothing was changed.
          </p>
        </section>
      ) : null}

      {actions.length ? (
        <section className="glass panel xander-pending">
          <div className="card-head">
            <div>
              <span className="label">Waiting for you</span>
              <h2>Proposals</h2>
            </div>
            <span className="tiny faint">Nothing below has happened yet</span>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            {actions.map((action) => (
              <div className="xander-action" key={action.id}>
                <span className={`xander-action-kind ${action.kind}`}>
                  <Icon
                    name={
                      action.kind === "note"
                        ? "book"
                        : action.kind === "reminder"
                          ? "clock"
                          : action.kind === "task"
                            ? "checkSquare"
                            : "lightbulb"
                    }
                    size={15}
                  />
                </span>
                <div className="grow">
                  <strong>{action.summary}</strong>
                  <span className="tiny faint">
                    Expires {relative(action.expires_at)} · nothing is written until you confirm
                  </span>
                </div>
                <button className="btn btn-sm btn-ghost" onClick={() => void cancelAction(action)}>
                  Cancel
                </button>
                <button className="btn btn-sm btn-primary" onClick={() => void confirmAction(action)}>
                  <Icon name="check" size={13} /> Confirm
                </button>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {savedHref ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 14 }}>
          <Icon name="check" size={16} />
          <span className="small grow">Written. You can open it now.</span>
          <button
            className="btn btn-sm"
            onClick={() => {
              window.location.hash = savedHref;
            }}
          >
            <Icon name="arrowUpRight" size={14} /> Open
          </button>
        </div>
      ) : null}

      <section className="glass panel xander-model">
        <div className="card-head">
          <div>
            <span className="label">Model</span>
            <h2>Local model</h2>
          </div>
          <Badge
            tone={model.data?.reachable === true ? "ok" : model.data?.reachable === false ? "danger" : "neutral"}
            dot
          >
            {model.data
              ? model.data.reachable === true
                ? `${model.data.models.length} model${model.data.models.length === 1 ? "" : "s"} answering`
                : model.data.reachable === false
                  ? "unreachable"
                  : "not probed"
              : "reading…"}
          </Badge>
        </div>
        <p className="small muted">
          Aurora can run its own brain: llama.cpp or Ollama on this board, answering over an OpenAI-compatible
          endpoint. No account, no key, and no request leaves the house.
        </p>
        <div className="row wrap" style={{ gap: 10, alignItems: "flex-end" }}>
          <label className="small row" style={{ gap: 6, alignItems: "center" }}>
            <input
              type="checkbox"
              checked={modelDraft.enabled}
              onChange={(event) => setModelDraft({ ...modelDraft, enabled: event.target.checked })}
            />
            <span>Use a local model</span>
          </label>
          <label className="small" style={{ display: "grid", gap: 4 }}>
            <span className="tiny faint">Endpoint</span>
            <input
              value={modelDraft.endpoint}
              aria-label="Local model endpoint"
              placeholder="http://127.0.0.1:8080/v1"
              onChange={(event) => setModelDraft({ ...modelDraft, endpoint: event.target.value })}
            />
          </label>
          <label className="small" style={{ display: "grid", gap: 4 }}>
            <span className="tiny faint">Model</span>
            <input
              value={modelDraft.name}
              aria-label="Local model name"
              placeholder="qwen2.5-0.5b-instruct-q4_k_m"
              onChange={(event) => setModelDraft({ ...modelDraft, name: event.target.value })}
            />
          </label>
          <button className="btn btn-primary btn-sm" onClick={() => void saveModel()} disabled={savingModel}>
            {savingModel ? <Spinner size={13} /> : <Icon name="save" size={14} />} Save
          </button>
          <button className="btn btn-sm btn-ghost" onClick={() => void probeModel()} disabled={probing}>
            {probing ? <Spinner size={13} /> : <Icon name="plug" size={13} />} Test connection
          </button>
        </div>

        {model.data?.models.length ? (
          <div className="row wrap" style={{ gap: 6 }}>
            {model.data.models.map((entry) => (
              <button
                key={entry}
                className={`chip ${entry === modelDraft.name ? "active" : ""}`}
                onClick={() => setModelDraft({ ...modelDraft, name: entry, enabled: true })}
              >
                {entry}
              </button>
            ))}
          </div>
        ) : null}

        <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
          <span className="tiny faint">
            {local.data?.platform.prebuilt
              ? "Let Aurora fetch the model and llama.cpp onto this board itself — no shell, no root."
              : "Aurora can fetch the model here; llama.cpp must already be installed on this platform."}
          </span>
          {(local.data?.catalog ?? []).map((entry) => (
            <button
              key={entry.key}
              className="btn btn-sm"
              disabled={localBusy !== "" || installing}
              onClick={() => void installLocalModel(entry.key)}
            >
              {entry.label} · {Math.round(entry.bytes / 1024 / 1024)} MB
            </button>
          ))}
        </div>

        {installing ? (
          <div className="small" style={{ display: "grid", gap: 4 }}>
            <span>
              {local.data?.state.message || "Working"} · {Math.round((local.data?.state.bytes ?? 0) / 1024 / 1024)} of{" "}
              {Math.round((local.data?.state.total ?? 0) / 1024 / 1024)} MB
            </span>
            <progress value={progress} max={100} aria-label="Download progress" />
          </div>
        ) : null}

        <div className="row wrap small" style={{ gap: 14 }}>
          <span>
            <Icon name={local.data?.model.installed ? "check" : "info"} size={13} />{" "}
            {local.data?.model.installed
              ? `${local.data.model.file} · ${Math.round(local.data.model.size / 1024 / 1024)} MB on disk`
              : "no model file downloaded yet"}
          </span>
          <span>
            <Icon name={local.data?.server.running ? "check" : "info"} size={13} />{" "}
            {local.data?.server.running
              ? `llama-server running on port ${local.data.server.port} (pid ${local.data.server.pid})`
              : local.data?.server.reason || "model server not running"}
          </span>
        </div>

        {local.data?.state.error ? (
          <Callout tone="danger" title="The install stopped">
            {local.data.state.error}
          </Callout>
        ) : null}

        <div className="row wrap" style={{ gap: 6 }}>
          <button
            className="btn btn-sm btn-ghost"
            disabled={localBusy !== "" || installing || !local.data?.model.installed}
            onClick={() => void controlLocal("start")}
          >
            Start
          </button>
          <button
            className="btn btn-sm btn-ghost"
            disabled={localBusy !== "" || !local.data?.server.running}
            onClick={() => void controlLocal("stop")}
          >
            Stop
          </button>
          {confirmingModel ? (
            <span className="row" style={{ gap: 6 }}>
              <span className="small">Delete the downloaded model file?</span>
              <button className="btn btn-sm" onClick={() => void removeLocalModel()}>Remove</button>
              <button className="btn btn-sm btn-ghost" onClick={() => setConfirmingModel(false)}>Cancel</button>
            </span>
          ) : (
            <button
              className="btn btn-sm btn-ghost"
              disabled={localBusy !== "" || !local.data?.model.installed}
              onClick={() => setConfirmingModel(true)}
            >
              Remove model
            </button>
          )}
        </div>

        {model.data?.reachable === false ? (
          <Callout tone="warn" title="The model is not answering">
            {model.data.reason}
            {model.data.advice ? <span className="small"> {model.data.advice}</span> : null}
          </Callout>
        ) : null}

        {model.data?.reachable === true && model.data.reason ? (
          <p className="small">
            <Icon name="info" size={13} /> {model.data.reason}
          </p>
        ) : null}

        <p className="tiny faint">
          Install writes the model and llama.cpp into <code>data/models</code>; nothing is installed system-wide and no
          root is needed. On a board without a prebuilt llama.cpp, {" "}
          <code>deploy/orange-pi/install-local-model.sh</code> does the same job from a shell. A hosted model still
          works through <code>AURORA_XANDER_KEY</code>. The briefing, diagnostics and proposals need neither.
        </p>
      </section>

      <section className="glass panel xander-chat">
        <div className="card-head">
          <div>
            <span className="label">Conversation</span>
            <h2>Ask Xander</h2>
          </div>
          <span className="tiny faint">{messages.length ? `${messages.length} messages kept locally` : "nothing kept yet"}</span>
        </div>

        <div className="xander-log" ref={log} aria-live="polite">
          {messages.length ? (
            messages.map((message) => (
              <div className={`xander-msg ${message.role}`} key={`${message.id}-${message.created_at}`}>
                <div className="xander-msg-head">
                  <strong>{message.role === "user" ? "You" : "Xander"}</strong>
                  <span className="tiny faint">{relative(message.created_at)}</span>
                </div>
                <p>{message.content}</p>
              </div>
            ))
          ) : (
            <Empty icon="sparkles" title="No conversation yet">
              Ask about a drive, a backup, a failing service or the numbers on the dashboard. Xander answers from
              Aurora's own state.
            </Empty>
          )}
          {sending ? (
            <div className="xander-msg assistant">
              <div className="xander-msg-head">
                <strong>Xander</strong>
              </div>
              <p className="row" style={{ gap: 8, alignItems: "center" }}>
                <Spinner size={14} /> <span className="small muted">thinking…</span>
              </p>
            </div>
          ) : null}
        </div>

        {navigation ? (
          <div className="xander-nav">
            <Icon name="arrowUpRight" size={14} />
            <span className="small grow">Xander suggests {navigation.label}.</span>
            <button className="btn btn-sm" onClick={() => { window.location.hash = `#/${navigation.id}`; }}>
              Open {navigation.label}
            </button>
          </div>
        ) : null}

        {error ? (
          <Callout tone="danger" title="Xander could not answer">
            {error}
            <p className="tiny faint" style={{ marginTop: 6 }}>
              Without a model, Xander still handles “remind me…”, “add a note…”, “take me to…” and “what's wrong?”.
            </p>
          </Callout>
        ) : null}

        {voiceError ? (
          <Callout tone="warn" title="Voice input">
            {voiceError}
          </Callout>
        ) : null}

        <div className="xander-chips">
          {LOCAL_PROMPTS.map((prompt) => (
            <button key={prompt} className="xander-chip" disabled={sending} onClick={() => void send(prompt)}>
              {prompt}
            </button>
          ))}
          {PROMPTS.map((prompt) => (
            <button
              key={prompt}
              className="xander-chip"
              disabled={sending || !data?.ready}
              title={data?.ready ? undefined : "Needs a model"}
              onClick={() => void send(prompt)}
            >
              {prompt}
            </button>
          ))}
        </div>

        <form
          className="xander-composer"
          onSubmit={(event) => {
            event.preventDefault();
            void send(draft);
          }}
        >
          <textarea
            aria-label="Message Xander"
            rows={2}
            value={draft}
            maxLength={data?.limits.message ?? 2000}
            placeholder="Ask Xander, dictate with the microphone, or say “remind me to…”"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send(draft);
              }
            }}
          />
          {voiceSupported ? (
            <button
              type="button"
              className={`btn mic-btn ${listening ? "listening" : ""}`}
              onClick={() => (listening ? stopVoice() : startVoice())}
              aria-label={listening ? "Stop listening" : "Speak instead of typing"}
              title={listening ? "Listening — press to stop" : "Speak instead of typing"}
            >
              <Icon name="mic" size={15} />
              {listening ? "Listening" : "Speak"}
            </button>
          ) : null}
          <button className="btn btn-primary" type="submit" disabled={sending || !draft.trim()}>
            {sending ? <Spinner size={14} /> : <Icon name="arrowUpRight" size={15} />} Send
          </button>
        </form>

        <p className="tiny faint">
          Voice is transcribed by your browser and sent to Aurora's own API as text. Xander has no shell and cannot
          change a setting; a note, task, idea or reminder is a proposal you confirm, and everything else happens on
          its own page, behind that page's own confirmation.
        </p>
      </section>
    </div>
  );
}
