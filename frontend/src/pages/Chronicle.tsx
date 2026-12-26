import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Callout } from "../components/ui";
import {
  chronicleRequest,
  normalisePairRequest,
  useChronicleStatus,
  type ChronicleDevice,
  type ChroniclePairRequest,
  type ChronicleStatus,
} from "../lib/chronicle";
import { bytes, relative } from "../lib/format";
import { api } from "../lib/api";

type ChronicleDrive = {
  id: string;
  label: string;
  preferred: boolean;
  readOnly: boolean;
  writable: boolean;
  totalBytes: number | null;
  freeBytes: number | null;
};

type ChronicleDrives = {
  drives: ChronicleDrive[];
  preferred: string | null;
  configuredNames: string[];
};

/** Chronicle: auto-discovery state and pairing for the phone companion. */
export function Chronicle() {
  const { data, error, loading, reload, setData } = useChronicleStatus(4000);
  const [pairRequest, setPairRequest] = useState<ChroniclePairRequest | null>(null);
  const [drives, setDrives] = useState<ChronicleDrives | null>(null);
  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [copied, setCopied] = useState("");
  const [remote, setRemote] = useState<{ enabled: boolean; configured: boolean; url: string; key: string } | null>(null);

  const loadRemote = useCallback(async () => {
    try {
      setRemote(await api<{ enabled: boolean; configured: boolean; url: string; key: string }>("/status/remote"));
    } catch {
      // Remote access card stays hidden if the status endpoint is unavailable.
    }
  }, []);

  useEffect(() => {
    void loadRemote();
  }, [loadRemote]);

  // The phone asks Aurora to pair (GET /pair-request). This page only reads
  // the open request; it never creates one, so a request is shown only when a
  // phone really asked.
  const loadPairRequest = useCallback(async () => {
    try {
      const next = await chronicleRequest<unknown>("/pair-request/incoming");
      setPairRequest(normalisePairRequest(next));
    } catch {
      // The status card already reports connection problems.
    }
  }, []);

  // Connected drives change when a USB stick is plugged in or removed.
  const loadDrives = useCallback(async () => {
    try {
      setDrives(await chronicleRequest<ChronicleDrives>("/drives"));
    } catch {
      // The status card already reports connection problems.
    }
  }, []);

  useEffect(() => {
    void loadPairRequest();
    const timer = window.setInterval(() => void loadPairRequest(), 3000);
    return () => window.clearInterval(timer);
  }, [loadPairRequest]);

  useEffect(() => {
    void loadDrives();
    const timer = window.setInterval(() => void loadDrives(), 8000);
    return () => window.clearInterval(timer);
  }, [loadDrives]);

  async function sendPairRequest() {
    setBusy("pair");
    setActionError("");
    try {
      const next = await chronicleRequest<unknown>("/pair-request", { method: "POST" });
      setPairRequest(normalisePairRequest(next));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Aurora could not send the request.");
    } finally {
      setBusy("");
    }
  }

  async function acceptRequest() {
    if (!pairRequest?.requestId) return;
    setBusy("accept");
    setActionError("");
    try {
      const next = await chronicleRequest<unknown>("/pair-request/accept", {
        method: "POST",
        body: JSON.stringify({ requestId: pairRequest.requestId }),
      });
      const normalised = normalisePairRequest(next);
      if (normalised.requestId || normalised.approved) {
        setPairRequest({ ...pairRequest, ...normalised, pending: true, approved: true });
      }
      await reload(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Aurora could not accept this phone.");
    } finally {
      setBusy("");
    }
  }

  async function declineRequest() {
    if (!pairRequest?.requestId) return;
    setBusy("decline");
    setActionError("");
    try {
      await chronicleRequest("/pair-request/decline", {
        method: "POST",
        body: JSON.stringify({ requestId: pairRequest.requestId }),
      });
      setPairRequest({ ...pairRequest, pending: false, approved: false, reason: "declined", state: "declined" });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Aurora could not decline this request.");
    } finally {
      setBusy("");
    }
  }

  async function checkNow() {
    setBusy("check");
    setActionError("");
    try {
      const next = await chronicleRequest<ChronicleStatus>("/status/check", { method: "POST" });
      setData(next);
      void loadPairRequest();
      void loadDrives();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Aurora could not check right now.");
    } finally {
      setBusy("");
    }
  }

  async function forget(device: ChronicleDevice) {
    setBusy(device.id);
    setActionError("");
    try {
      await chronicleRequest(`/devices/${encodeURIComponent(device.id)}/revoke`, { method: "POST" });
      await reload(true);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "That device could not be removed.");
    } finally {
      setBusy("");
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
      window.setTimeout(() => setCopied(""), 1800);
    } catch {
      setActionError("Copy is not available in this browser. Select the address text instead.");
    }
  }

  const connected = Boolean(data?.connected);
  const devices = Array.isArray(data?.devices) ? data.devices : [];
  const urls = Array.isArray(data?.urls) ? data.urls : [];
  const hostnames = Array.isArray(data?.discovery?.hostnames) ? data.discovery.hostnames : [];
  const codeRequired = Boolean(pairRequest?.codeRequired ?? data?.pairing?.required);
  const inviteHint = data?.pairing?.qr?.invite || "aurora";
  const pending = Boolean(pairRequest?.pending);
  const incoming = pending && pairRequest?.source === "phone";
  const offered = pending && pairRequest?.source !== "phone";
  const approved = Boolean(pairRequest?.approved);
  const requestLabel =
    pairRequest?.deviceLabel ||
    (pairRequest?.requesterIp ? `Phone at ${pairRequest.requesterIp}` : "A phone on this Wi-Fi");
  const pairState = connected
    ? "A phone is connected. Nothing more to do."
    : incoming
      ? approved
        ? codeRequired
          ? "Accepted. Enter the pairing code in Chronicle on the phone, then tap Connect."
          : "Accepted automatically on this home Wi-Fi. Open Chronicle on the phone and tap Connect. No code to type."
        : "A phone wants to pair. Tap Accept phone to allow it, then enter the pairing code in Chronicle."
      : offered
        ? "Pair request ready. Open Chronicle on the phone and tap Connect. No code to type."
        : pairRequest?.reason === "declined"
          ? "The phone said Not now. Tap Send pair request when you are ready."
          : "Waiting for a phone on the same Wi-Fi…";
  const heroMessage = data?.message ?? (error
    ? "Aurora could not read the Chronicle status. It keeps trying in the background."
    : loading
      ? "Checking the local network…"
      : "Waiting for the first check.");
  const discoveryReason = data?.discovery?.reason ?? "";
  const discoveryText = data?.discovery?.advertised
    ? `On this Wi-Fi: ${hostnames.length ? hostnames.map((host) => `http://${host}:${data.discovery.port}`).join(", ") : "mDNS is on"}.`
    : discoveryReason === "avahi-service"
      ? "Wi-Fi discovery is served by Avahi (the system mDNS service)."
      : "Wi-Fi discovery starts when Aurora runs as the service user on the Pi.";

  return (
    <div className="page chron-page">
      <header className="page-head">
        <div>
          <span className="eyebrow">Phone companion</span>
          <h1>Chronicle</h1>
          <p>
            Aurora finds Chronicle on your home network by itself. There is no address to type into Aurora.
            When Chronicle is off, Aurora keeps looking in the background.
          </p>
        </div>
        <div className="page-actions">
          <Badge tone={connected ? "ok" : "warn"} dot>
            {connected ? "Connected" : "Not connected"}
          </Badge>
          <button className="btn btn-secondary" onClick={() => void sendPairRequest()} disabled={busy === "pair" || connected}>
            <Icon name="qr" size={15} />
            {busy === "pair" ? "Sending…" : "Send pair request"}
          </button>
          <button className="btn btn-primary" onClick={() => void checkNow()} disabled={busy === "check"}>
            <Icon name={busy === "check" ? "refresh" : "search"} size={15} className={busy === "check" ? "spin" : undefined} />
            {busy === "check" ? "Looking…" : "Check now"}
          </button>
        </div>
      </header>

      {error ? (
        <Callout tone="danger" title="Chronicle status unavailable">
          {error} The page stays open and tries again every few seconds.
        </Callout>
      ) : null}
      {actionError ? (
        <Callout tone="warn" title="That did not work">
          {actionError}
        </Callout>
      ) : null}

      <section className={`glass panel chron-hero ${connected ? "is-on" : "is-off"}`}>
        <div className="chron-hero-main">
          <span className={`chron-orb ${connected ? "on" : "off"}`} aria-hidden="true">
            <Icon name={connected ? "check" : "refresh"} size={26} />
          </span>
          <div className="grow">
            <span className="label">{connected ? "Live connection" : "Still looking"}</span>
            <h2>{connected ? "Chronicle is connected" : "Chronicle is not running"}</h2>
            <p className="small muted">{heroMessage}</p>
            <div className="chron-stats">
              <span><b>{connected ? (data?.mode === "device" ? "Phone" : "LAN service") : "—"}</b> link</span>
              <span><b>{data?.device?.label ?? (connected ? data?.peer?.serverName : "—") ?? "—"}</b> device</span>
              <span><b>{data?.attempts ?? 0}</b> checks</span>
              <span><b>every {data?.intervalSeconds ?? 8}s</b> retry</span>
              <span><b>{data?.checkedAt ? relative(data.checkedAt) : "—"}</b> last check</span>
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-2 chron-grid">
        <section className="glass panel chron-card">
          <div className="card-head">
            <div>
              <span className="label">Pairing</span>
              <h2>Connect the phone</h2>
            </div>
            <Icon name="qr" size={19} />
          </div>
          <div className={`chron-pair-state ${connected || approved ? "is-on" : ""}`}>
            <Icon name={connected || approved ? "check" : pending ? "link" : "refresh"} size={15} />
            <span>{pairState}</span>
          </div>
          {pending && pairRequest ? (
            <div className={`chron-request ${approved ? "is-approved" : ""}`}>
              <div className="chron-request-head">
                <span className={`chron-device-dot ${approved ? "on" : "off"}`} aria-hidden="true" />
                <div className="grow">
                  <strong>{incoming ? requestLabel : "Pair request from Aurora"}</strong>
                  <span className="tiny faint">
                    {pairRequest.source === "phone" ? "Asked by the phone" : "Sent from this page"}
                    {pairRequest.requesterIp ? ` · ${pairRequest.requesterIp}` : ""}
                    {pairRequest.appVersion ? ` · Chronicle ${pairRequest.appVersion}` : ""}
                    {pairRequest.expiresInSeconds
                      ? ` · expires in ${Math.max(1, Math.round(pairRequest.expiresInSeconds / 60))} min`
                      : ""}
                  </span>
                </div>
                {approved ? (
                  <div className="chron-request-actions">
                    <Badge tone="ok">Accepted</Badge>
                    {offered ? (
                      <button className="btn btn-sm btn-secondary" onClick={() => void declineRequest()} disabled={busy === "decline"}>
                        {busy === "decline" ? "Cancelling…" : "Cancel"}
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <div className="chron-request-actions">
                    <button className="btn btn-primary" onClick={() => void acceptRequest()} disabled={busy === "accept"}>
                      <Icon name={busy === "accept" ? "refresh" : "check"} size={15} className={busy === "accept" ? "spin" : undefined} />
                      {busy === "accept" ? "Accepting…" : "Accept phone"}
                    </button>
                    <button className="btn btn-secondary" onClick={() => void declineRequest()} disabled={busy === "decline"}>
                      {busy === "decline" ? "Declining…" : "Decline"}
                    </button>
                  </div>
                )}
              </div>
            </div>
          ) : null}
          <ol className="chron-steps">
            <li>
              <strong>Open Chronicle on the phone on the same Wi-Fi.</strong>
              <span>
                The phone asks Aurora to pair. On the home Wi-Fi Aurora accepts it at once unless a pairing code is
                set; this page shows the request. Tap <b>Accept phone</b> only if the request is waiting, then tap
                Connect in Chronicle. No code is typed.
              </span>
            </li>
            <li>
              <strong>Use this server address if the phone asks.</strong>
              <span>
                The phone finds Aurora on the home network by itself. If it does not, pick the address below or
                scan a QR with this URL. {discoveryText}
              </span>
              <div className="chron-urls">
                {urls.length ? (
                  urls.map((url) => (
                    <button key={url} className="chron-url" onClick={() => void copy(url)} title="Copy address">
                      <span className="mono">{url}</span>
                      <span className="chron-copy">{copied === url ? "Copied" : <Icon name="copy" size={14} />}</span>
                    </button>
                  ))
                ) : (
                  <span className="tiny faint">Address appears once Aurora has a LAN address.</span>
                )}
              </div>
            </li>
            <li>
              <strong>Only if you pair by hand.</strong>
              <span>
                {data?.pairing?.hint ?? "Type any invite code, for example aurora."} Chronicle shows the server name and ID before it pairs.
              </span>
              {codeRequired ? (
                <span className="chron-note">A pairing code is set on Aurora. On the phone, type that code after you tap Connect.</span>
              ) : (
                <span className="chron-note">Invite code to type on the phone: <b className="mono">{inviteHint}</b></span>
              )}
            </li>
          </ol>
          <div className="chron-endpoint">
            <Icon name="link" size={14} />
            <span>
              API endpoint <code className="mono">{data?.apiBase ?? "/api/chronicle/v1"}</code> · server ID{" "}
              <code className="mono">{data?.serverId ?? "—"}</code>
            </span>
          </div>
        </section>

        <section className="glass panel chron-card">
          <div className="card-head">
            <div>
              <span className="label">Devices</span>
              <h2>Paired phones</h2>
            </div>
            <Badge>{devices.length}</Badge>
          </div>
          {!devices.length ? (
            <div className="empty">
              <span className="icon"><Icon name="archive" size={20} /></span>
              <strong>No Chronicle phone paired yet</strong>
              <p>Pair from the Chronicle app once. After pairing, Aurora remembers the phone and connects to it by itself.</p>
            </div>
          ) : (
            <div className="chron-devices">
              {devices.map((device) => (
                <div key={device.id} className={`chron-device ${device.online ? "online" : ""}`}>
                  <span className={`chron-device-dot ${device.online ? "on" : "off"}`} aria-hidden="true" />
                  <div className="grow">
                    <strong>{device.label || "Android device"}</strong>
                    <span className="tiny faint">
                      {device.platform || "android"}
                      {device.appVersion ? ` · v${device.appVersion}` : ""}
                      {device.lastIp ? ` · ${device.lastIp}` : ""}
                    </span>
                    <span className="tiny faint">
                      {device.online ? "Connected now" : `Last seen ${relative(device.lastSeenAt)}`}
                    </span>
                  </div>
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={() => void forget(device)}
                    disabled={busy === device.id}
                  >
                    {busy === device.id ? "Removing…" : "Forget"}
                  </button>
                </div>
              ))}
            </div>
          )}
          <p className="tiny faint chron-foot">
            Aurora remembers each accepted phone. When the phone opens Chronicle again it connects with its saved
            token; no second Accept is needed. A paired phone counts as connected while the Chronicle app talks to Aurora.
          </p>
        </section>
      </div>

      <section className="glass panel chron-card">
        <div className="card-head">
          <div>
            <span className="label">Upload drive</span>
            <h2>Where phone uploads go</h2>
          </div>
          <Icon name="drive" size={19} />
        </div>
        {drives && drives.drives.length ? (
          <div className="chron-devices">
            {drives.drives.map((drive) => (
              <div key={drive.id} className={`chron-device ${drive.id === drives.preferred ? "online" : ""}`}>
                <span className={`chron-device-dot ${drive.id === drives.preferred ? "on" : "off"}`} aria-hidden="true" />
                <div className="grow">
                  <strong>{drive.label || "Drive"}</strong>
                  <span className="tiny faint">
                    {typeof drive.freeBytes === "number" ? `${bytes(drive.freeBytes)} free` : "Space not reported"}
                    {drive.readOnly || !drive.writable ? " · read-only" : ""}
                  </span>
                </div>
                {drive.id === drives.preferred ? <Badge tone="ok">preferred</Badge> : null}
              </div>
            ))}
          </div>
        ) : (
          <p className="tiny faint">No drive is connected to Aurora yet. Plug in a USB drive (CHILLDRIVE by default) and phone uploads go to that drive.</p>
        )}
        <p className="tiny faint chron-foot">
          Preferred drive names from Settings: {drives?.configuredNames?.length ? drives.configuredNames.join(", ") : "none — first connected drive"}. In Chronicle on the phone, Settings → Upload drive lets you pick another connected drive. Aurora saves each upload in a Chronicle folder on the chosen drive and never writes it to another path.
        </p>
      </section>

      <section className="glass panel chron-card">
        <div className="card-head">
          <div>
            <span className="label">Remote access</span>
            <h2>Aurora away from home</h2>
          </div>
          <Badge tone={remote?.configured ? "ok" : "neutral"}>{remote?.configured ? "ready" : "not set up"}</Badge>
        </div>
        {remote?.configured ? (
          <>
            <div className="chron-endpoint">
              <Icon name="link" size={14} />
              <span>Remote address <code className="mono">{remote.url}</code></span>
            </div>
            <div className="chron-endpoint">
              <Icon name="shield" size={14} />
              <span>Remote key <code className="mono">{remote.key}</code></span>
            </div>
            <p className="tiny faint chron-foot">
              Type this address and key once in Chronicle: Settings → Remote access. Pairing on the home Wi-Fi
              saves them on the phone automatically. At home Chronicle uses the local address; away it uses this
              https address. Keep the key private. Open Remote Access to turn it on or off.
            </p>
            <a className="btn btn-sm" href="#/remote-access" style={{ marginTop: 8 }}>
              <Icon name="cloud" size={13} /> Open Remote Access
            </a>
          </>
        ) : (
          <p className="tiny faint chron-foot">
            Open <a href="#/remote-access">Remote Access</a> to connect this Pi to the Cloudflare Worker and turn it on.
            The Worker and KV store are created once with <code className="mono">deploy/cloudflare-tunnel.sh</code>.
            See docs/remote-access.md.
          </p>
        )}
      </section>

      <Callout title="How auto-connect works">
        Aurora serves the Chronicle routes at <code className="mono">/api/chronicle/v1</code> and announces{" "}
        <code className="mono">_chronicle._tcp</code> and <code className="mono">_aurora._tcp</code> on the local network as
        the Aurora service user, so discovery works after an Update Centre update too. Chronicle finds Aurora there,
        asks for pairing, and Aurora accepts it at once on the home Wi-Fi unless a pairing code is set. This page
        shows the request; Accept phone is only needed when a pairing code is set. A remembered phone reconnects
        with its saved token and needs no Accept again. The background loop checks every {data?.intervalSeconds ?? 8} seconds.
      </Callout>
    </div>
  );
}
