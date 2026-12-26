import { useCallback, useState } from "react";
import { Badge, Callout, Modal, useToast } from "../components/ui";
import { PageFrame } from "../components/records";
import { Icon } from "../components/Icon";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";

type ApplyResult = {
  ok: boolean;
  available?: boolean;
  exit_code?: number;
  message?: string;
};

type RemoteAccessStatus = {
  enabled: boolean;
  configured: boolean;
  has_credentials: boolean;
  disabled: boolean;
  url: string;
  key: string;
  provider: string;
  tunnel_active: boolean | null;
  apply_available: boolean;
  remote_login_path: string;
  workers_dev: boolean;
  no_token_needed: boolean;
  apply?: ApplyResult;
};

type ConfirmMode = "configure" | "enable" | "disable";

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

export function RemoteAccess() {
  const toast = useToast();
  const status = useApi<RemoteAccessStatus>("/remote-access");
  const [showKey, setShowKey] = useState(false);
  const [copied, setCopied] = useState("");
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState("");
  const [key, setKey] = useState("");
  const [formError, setFormError] = useState("");
  const [mode, setMode] = useState<ConfirmMode | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [applyResult, setApplyResult] = useState<ApplyResult | null>(null);

  const data = status.data;
  const hasCredentials = Boolean(data?.has_credentials);
  const enabled = Boolean(data?.enabled);
  const disabled = Boolean(data?.disabled);
  const showForm = !hasCredentials || editing;
  const tone = enabled ? "ok" : disabled ? "warn" : "neutral";
  const badgeText = enabled ? "On" : disabled ? "Off" : "Not set up";
  const tunnelTone = !enabled ? "neutral" : data?.tunnel_active === true ? "ok" : data?.tunnel_active === false ? "warn" : "neutral";
  const tunnelText = !enabled ? "Tunnel off" : data?.tunnel_active === true ? "Tunnel active" : data?.tunnel_active === false ? "Tunnel not active" : "Tunnel status unknown";

  const copy = useCallback(
    async (text: string, label: string) => {
      const ok = await copyText(text);
      if (ok) {
        setCopied(label);
        window.setTimeout(() => setCopied(""), 1800);
      } else {
        toast("error", "Copy failed", "Select the text and copy it by hand.");
      }
    },
    [toast],
  );

  const openConfirm = useCallback(() => {
    setFormError("");
    setActionError("");
    if (!hasCredentials || editing) {
      if (!url.trim() || !key.trim()) {
        setFormError("Type the remote address and remote key first.");
        return;
      }
      setMode("configure");
    } else {
      setMode(enabled ? "disable" : "enable");
    }
  }, [hasCredentials, editing, url, key, enabled]);

  const runAction = useCallback(async () => {
    const target = mode;
    if (!target) return;
    setBusy(true);
    setActionError("");
    setApplyResult(null);
    try {
      let result: RemoteAccessStatus;
      if (target === "configure") {
        result = await api<RemoteAccessStatus>("/remote-access/configure", {
          method: "POST",
          body: { url: url.trim(), key: key.trim(), confirm: true },
        });
      } else if (target === "enable") {
        result = await api<RemoteAccessStatus>("/remote-access/enable", {
          method: "POST",
          body: { confirm: true },
        });
      } else {
        result = await api<RemoteAccessStatus>("/remote-access/disable", {
          method: "POST",
          body: {},
        });
      }
      setMode(null);
      setEditing(false);
      setKey("");
      setShowKey(false);
      setApplyResult(result.apply || null);
      status.setData(result);
      if (result.apply) {
        if (result.apply.ok) {
          toast(
            "success",
            target === "disable" ? "Remote access is off" : target === "configure" ? "Remote access connected" : "Remote access is on",
            result.apply.message || "The change is saved.",
          );
        } else {
          toast("error", "Saved, but the tunnel did not update", result.apply.message || "Check the tunnel helper on the Pi.");
        }
      }
      window.setTimeout(() => void status.reload(true), 3000);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "The change could not be saved.");
    } finally {
      setBusy(false);
    }
  }, [mode, url, key, status, toast]);

  if (status.error && !data) {
    return (
      <PageFrame eyebrow="System" title="Remote Access" lede="Cloudflare tunnel status, remote key and phone pairing.">
        <Callout tone="danger" title="Remote Access is not available">
          {status.error.message}
        </Callout>
      </PageFrame>
    );
  }

  return (
    <PageFrame
      eyebrow="System"
      title="Remote Access"
      lede="Reach Aurora away from home through the Cloudflare Worker. The home network stays open as before; internet requests need the remote key."
      badge={badgeText}
    >
      {data ? (
        <>
          {enabled ? (
            <Callout title="Remote access is on">
              <span>
                Open the remote address below on mobile data. Aurora asks for the remote key once, then keeps that browser signed in.
                The Terminal page works through the same address because the Worker forwards the WebSocket upgrade and the client IP.
              </span>
            </Callout>
          ) : disabled ? (
            <Callout tone="warn" title="Remote access is off">
              <span>
                Requests through Cloudflare are refused. Aurora still works on the home network. Press <strong>Turn on remote access</strong> to start it again.
              </span>
            </Callout>
          ) : (
            <Callout tone="info" title="Remote access is not set up on this Pi yet">
              <span>
                The Cloudflare Worker and its KV store are created once by <code className="mono small">deploy/cloudflare-tunnel.sh</code>.
                To connect this Pi, save the Worker address and its remote key below, then turn it on. No Cloudflare API token is stored on the Pi.
              </span>
            </Callout>
          )}

          {applyResult ? (
            <Callout tone={applyResult.ok ? "info" : "warn"} title={applyResult.ok ? "Tunnel helper finished" : "Tunnel helper needs attention"}>
              <span>
                {applyResult.message || (applyResult.ok ? "The change was applied." : "The change was saved, but the tunnel helper did not finish.")}
                {applyResult.available === false ? " Finish the 1.0.16 update so /usr/local/sbin/aurora-remote is installed." : ""}
              </span>
            </Callout>
          ) : null}

          <section className="glass panel remote-card">
            <div className="card-head">
              <div>
                <span className="label">Cloudflare Worker</span>
                <h2>Remote address and key</h2>
              </div>
              <div className="row wrap" style={{ gap: 6, alignItems: "center" }}>
                <Badge tone={tone} dot>{badgeText}</Badge>
                {hasCredentials ? <Badge tone={tunnelTone} dot>{tunnelText}</Badge> : null}
              </div>
            </div>

            {hasCredentials ? (
              <div className="remote-details">
                <div className="remote-row">
                  <span className="label">Remote address</span>
                  <div className="remote-value">
                    <code className="mono small remote-code">{data?.url}</code>
                    <button className="btn btn-sm" onClick={() => void copy(data?.url || "", "address")}>
                      <Icon name="save" size={13} /> {copied === "address" ? "Copied" : "Copy"}
                    </button>
                    <a className="btn btn-sm" href={data?.url} target="_blank" rel="noreferrer">
                      <Icon name="link" size={13} /> Open remote address
                    </a>
                  </div>
                </div>
                <div className="remote-row">
                  <span className="label">Remote key</span>
                  <div className="remote-value">
                    <code className="mono small remote-code">{showKey ? data?.key : "•".repeat(Math.min(24, data?.key?.length || 16))}</code>
                    <button className="btn btn-sm" onClick={() => setShowKey((value) => !value)}>
                      <Icon name={showKey ? "lock" : "shield"} size={13} /> {showKey ? "Hide key" : "Show key"}
                    </button>
                    <button className="btn btn-sm" onClick={() => void copy(data?.key || "", "key")}>
                      <Icon name="save" size={13} /> {copied === "key" ? "Copied" : "Copy key"}
                    </button>
                  </div>
                </div>
                <p className="tiny faint">
                  Provider: {data?.provider || "cloudflare"}. The key is stored only on this Pi in a file only Aurora can read.
                  The Cloudflare API token is not stored and is not needed after the Worker is created.
                </p>
              </div>
            ) : null}

            <div className="row wrap remote-actions" style={{ gap: 8 }}>
              {!showForm ? (
                <button className={`btn ${enabled ? "" : "btn-primary"}`} onClick={openConfirm}>
                  <Icon name={enabled ? "stop" : "play"} size={14} /> {enabled ? "Turn off remote access" : "Turn on remote access"}
                </button>
              ) : null}
              {hasCredentials ? (
                <button className="btn btn-ghost" onClick={() => { setEditing((value) => !value); setFormError(""); setActionError(""); }}>
                  <Icon name="edit" size={13} /> {editing ? "Cancel change" : "Change address or key"}
                </button>
              ) : null}
              <a className="btn" href="#/chronicle">
                <Icon name="archive" size={13} /> Open Chronicle pairing
              </a>
              {hasCredentials ? (
                <a className="btn btn-ghost" href={data?.remote_login_path || "/remote-login"} target="_blank" rel="noreferrer">
                  <Icon name="login" size={13} /> Remote sign-in page
                </a>
              ) : null}
              <button className="btn btn-ghost" onClick={() => void status.reload(true)}>
                <Icon name="refresh" size={13} /> Refresh status
              </button>
            </div>

            {showForm ? (
              <div className="remote-form">
                <div className="label">{hasCredentials ? "Change the Worker connection" : "Connect this Pi to the Worker"}</div>
                <div className="remote-form-grid">
                  <label className="field">
                    <span>Remote address (https)</span>
                    <input
                      className="mono"
                      value={url}
                      placeholder="https://aurora-home.example.workers.dev"
                      autoCapitalize="off"
                      autoCorrect="off"
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(event) => setUrl(event.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>Remote key</span>
                    <input
                      className="mono"
                      type="password"
                      value={key}
                      placeholder="16 or more letters, digits, dash or underscore"
                      autoCapitalize="off"
                      autoCorrect="off"
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(event) => setKey(event.target.value)}
                    />
                  </label>
                  <button className="btn btn-primary" onClick={openConfirm} disabled={busy}>
                    <Icon name="cloud" size={14} /> Save and turn on
                  </button>
                </div>
                {formError ? <p className="remote-error">{formError}</p> : null}
                <p className="tiny faint">
                  This page uses only the remote address and remote key. It does not ask for or save a Cloudflare API token.
                  The Worker forwards Aurora&apos;s WebSocket terminal upgrade and passes the client IP.
                </p>
              </div>
            ) : null}

            {actionError ? <p className="remote-error">{actionError}</p> : null}
          </section>

          <section className="glass panel remote-steps">
            <div className="card-head">
              <div>
                <span className="label">Remote key and pairing</span>
                <h2>Use Aurora on the phone and in Chrome</h2>
              </div>
              <Icon name="shield" size={19} />
            </div>
            <ol className="remote-step-list">
              <li>
                <strong>In Chronicle (Android):</strong> pair on the home Wi-Fi. Aurora sends the remote address and remote key to the phone
                automatically. To type them by hand, open Chronicle → Settings → Remote access, paste the address and key, then press Save.
              </li>
              <li>
                <strong>In Chrome or any browser:</strong> open the remote address on mobile data. Type the remote key once on the sign-in page.
                That browser stays signed in with an HttpOnly cookie for one year. Use <strong>Remote sign-in page</strong> above to test the key form.
              </li>
              <li>
                <strong>Terminal away from home:</strong> after the browser is signed in, open Terminal over the same remote address. The Worker forwards
                the WebSocket upgrade and passes the client IP, and Aurora checks the remote key and same-origin before it opens the shell.
              </li>
              <li>
                <strong>Pairing status:</strong> <a href="#/chronicle">Open Chronicle</a> to see paired phones, accept a pair request, or send a pair request.
              </li>
            </ol>
            <p className="tiny faint">
              Anyone with the remote address and key can reach Aurora. Keep the key private. Turn remote access off here to refuse remote traffic at once.
            </p>
          </section>
        </>
      ) : (
        <section className="glass panel">
          <p className="muted small">Loading remote access status…</p>
        </section>
      )}

      {mode ? (
        <Modal
          title={mode === "configure" ? "Save and turn on remote access?" : mode === "enable" ? "Turn on remote access?" : "Turn off remote access?"}
          subtitle="Cloudflare remote access"
          icon="cloud"
          onClose={() => { if (!busy) setMode(null); }}
          footer={
            <>
              <button className="btn btn-ghost" onClick={() => setMode(null)} disabled={busy}>
                Cancel
              </button>
              <button className={`btn ${mode === "disable" ? "btn-danger" : "btn-primary"}`} onClick={() => void runAction()} disabled={busy}>
                {busy ? "Working…" : mode === "configure" ? "Save and turn on" : mode === "enable" ? "Turn on" : "Turn off"}
              </button>
            </>
          }
        >
          {mode === "configure" ? (
            <p className="small">
              Aurora saves <code className="mono small">{url.trim()}</code> and the remote key on this Pi, then starts the Cloudflare tunnel.
              The Cloudflare API token is not stored. Anyone with both can reach Aurora until you turn remote access off.
            </p>
          ) : mode === "enable" ? (
            <p className="small">
              Aurora starts the Cloudflare tunnel and accepts remote requests with the saved remote key. Anyone with the address and key can reach Aurora.
            </p>
          ) : (
            <p className="small">
              Aurora refuses remote requests at once and stops the Cloudflare tunnel. The home network keeps working. You can turn it on again later without a new Cloudflare API token.
            </p>
          )}
        </Modal>
      ) : null}
    </PageFrame>
  );
}
