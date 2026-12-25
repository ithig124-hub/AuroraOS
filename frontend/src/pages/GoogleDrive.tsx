import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar, Callout, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { bytes, relative } from "../lib/format";

type DriveFolder = { id: string; name: string; url: string };

type DriveStatus = {
  available: boolean;
  configured: boolean;
  connected: boolean;
  needsReauth: boolean;
  clientId: string;
  account: { email: string; name: string } | null;
  folder: DriveFolder | null;
  folderName: string;
  folderError: string;
  folderCheckedAt: string | null;
  message: string;
  redirectUris: { web: string; loopback: string };
  scope: string;
  chunkSize: number;
  connectedAt: string | null;
};

type ConnectReply = { authUrl: string; redirectUri: string; state: string; mode: string };

type DriveFile = { id: string; name: string; size: number; url: string };

type ChunkReply = {
  uploadId: string;
  done: boolean;
  offset: number;
  size: number;
  file?: DriveFile;
};

type UploadRow = {
  key: string;
  name: string;
  size: number;
  sent: number;
  state: "waiting" | "uploading" | "done" | "error";
  error?: string;
  url?: string;
};

function messageOf(err: unknown, fallback: string): string {
  if (err instanceof ApiError || err instanceof Error) return err.message || fallback;
  return fallback;
}

function putChunk(
  uploadId: string,
  offset: number,
  piece: Blob,
  onProgress: (loaded: number) => void,
): Promise<ChunkReply> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `/api/v1/gdrive/uploads/${encodeURIComponent(uploadId)}?offset=${offset}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded);
    };
    xhr.onerror = () => reject(new Error("Aurora could not be reached during the upload. Check the connection and try again."));
    xhr.onload = () => {
      let payload: { error?: { message?: string } } & Partial<ChunkReply> = {};
      try {
        payload = JSON.parse(xhr.responseText);
      } catch {
        payload = {};
      }
      if (xhr.status >= 200 && xhr.status < 300 && payload && typeof payload.offset === "number") {
        resolve(payload as ChunkReply);
      } else {
        reject(new Error(payload?.error?.message || `Upload failed (HTTP ${xhr.status}).`));
      }
    };
    xhr.send(piece);
  });
}

export function GoogleDrive() {
  const toast = useToast();
  const [status, setStatus] = useState<DriveStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ tone: "info" | "warn" | "danger"; text: string } | null>(null);

  const [showSetup, setShowSetup] = useState(false);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [savingClient, setSavingClient] = useState(false);

  const [connecting, setConnecting] = useState<"" | "auto" | "loopback">("");
  const [authLink, setAuthLink] = useState("");
  const [authMode, setAuthMode] = useState<"" | "auto" | "loopback">("");
  const [pastedLink, setPastedLink] = useState("");
  const [completing, setCompleting] = useState(false);
  const [showDesktop, setShowDesktop] = useState(false);
  const [finding, setFinding] = useState(false);

  const [uploads, setUploads] = useState<UploadRow[]>([]);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const result = await api<DriveStatus>("/gdrive/status");
      setStatus(result);
      setLoadError("");
      if (result.configured && clientId === "" && result.clientId) setClientId(result.clientId);
      return result;
    } catch (err) {
      setLoadError(messageOf(err, "Aurora could not read the Google Drive status."));
      return null;
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The OAuth callback returns to /#/gdrive?gdrive=connected (or =error).
  useEffect(() => {
    const hash = window.location.hash;
    const queryStart = hash.indexOf("?");
    if (queryStart >= 0) {
      const params = new URLSearchParams(hash.slice(queryStart + 1));
      const result = params.get("gdrive");
      if (result) {
        if (result === "connected") {
          setNotice({ tone: "info", text: "Google sign-in finished. Aurora is looking for your CHILLDRIVE folder…" });
          void load();
          window.setTimeout(() => void load(true), 1200);
        } else {
          const message = params.get("message") || "Google sign-in did not finish. Press Connect Google Drive to try again.";
          setNotice({ tone: "danger", text: message });
        }
        window.history.replaceState(null, "", `${window.location.pathname}#/gdrive`);
      }
    }
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // While a sign-in tab is open, refresh the status so the page changes by itself.
  useEffect(() => {
    if (!authLink || status?.connected) return;
    const timer = window.setInterval(() => void load(true), 3000);
    return () => window.clearInterval(timer);
  }, [authLink, status?.connected, load]);

  async function saveClient() {
    setSavingClient(true);
    setNotice(null);
    try {
      const next = await api<DriveStatus>("/gdrive/config", {
        method: "POST",
        body: { clientId: clientId.trim(), clientSecret: clientSecret.trim() },
      });
      setStatus(next);
      setClientSecret("");
      setShowSetup(false);
      toast("success", "OAuth client saved", "Now press Connect Google Drive and sign in with your Google account.");
    } catch (err) {
      setNotice({ tone: "danger", text: messageOf(err, "The OAuth client could not be saved.") });
    } finally {
      setSavingClient(false);
    }
  }

  async function startConnect(mode: "auto" | "loopback") {
    setConnecting(mode);
    setNotice(null);
    setAuthLink("");
    try {
      const result = await api<ConnectReply>("/gdrive/connect", { method: "POST", body: { mode } });
      setAuthLink(result.authUrl);
      setAuthMode(mode);
      setShowDesktop(mode === "loopback");
      const opened = window.open(result.authUrl, "_blank");
      if (!opened) {
        setNotice({ tone: "warn", text: "The browser blocked the sign-in tab. Use the sign-in link below instead." });
      } else if (mode === "auto") {
        setNotice({ tone: "info", text: "Finish signing in in the new tab. Aurora updates this page when Google sends you back." });
      } else {
        setNotice({
          tone: "info",
          text: "Sign in in the new tab. If the browser then shows a page that cannot be reached, copy the whole address from the address bar and paste it below.",
        });
      }
    } catch (err) {
      setNotice({ tone: "danger", text: messageOf(err, "Aurora could not start the Google sign-in.") });
    } finally {
      setConnecting("");
    }
  }

  async function finishPasted() {
    if (!pastedLink.trim()) return;
    setCompleting(true);
    setNotice(null);
    try {
      const next = await api<DriveStatus>("/gdrive/complete", {
        method: "POST",
        body: { redirectUrl: pastedLink.trim() },
      });
      setStatus(next);
      setAuthLink("");
      setPastedLink("");
      setNotice({ tone: "info", text: "Google sign-in finished. " + next.message });
    } catch (err) {
      setNotice({ tone: "danger", text: messageOf(err, "Aurora could not finish the sign-in with that link.") });
    } finally {
      setCompleting(false);
    }
  }

  async function findFolder() {
    setFinding(true);
    setNotice(null);
    try {
      const result = await api<{ found: boolean; message: string; status: DriveStatus }>("/gdrive/folder/detect", { method: "POST" });
      setStatus(result.status);
      setNotice({
        tone: result.found ? "info" : "warn",
        text: result.message || (result.found ? "CHILLDRIVE found." : "CHILLDRIVE was not found."),
      });
    } catch (err) {
      setNotice({ tone: "danger", text: messageOf(err, "Aurora could not search your Google Drive.") });
    } finally {
      setFinding(false);
    }
  }

  async function disconnect() {
    setConnecting("auto");
    setNotice(null);
    try {
      const next = await api<DriveStatus>("/gdrive/disconnect", { method: "POST" });
      setStatus(next);
      setAuthLink("");
      setUploads([]);
      toast("info", "Google Drive disconnected", "Aurora forgot the Google sign-in for this account.");
    } catch (err) {
      setNotice({ tone: "danger", text: messageOf(err, "Aurora could not disconnect Google Drive.") });
    } finally {
      setConnecting("");
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast("success", "Copied", text);
    } catch {
      setNotice({ tone: "warn", text: "Copy is not available here. Select the address and copy it by hand." });
    }
  }

  function patchUpload(key: string, patch: Partial<UploadRow>) {
    setUploads((rows) => rows.map((row) => (row.key === key ? { ...row, ...patch } : row)));
  }

  async function handleFiles(fileList: FileList | null) {
    if (!fileList || !fileList.length) return;
    const files = Array.from(fileList);
    if (fileInput.current) fileInput.current.value = "";
    setUploading(true);
    for (const file of files) {
      const key = `${file.name}-${file.size}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const fresh: UploadRow = { key, name: file.name, size: file.size, sent: 0, state: "waiting" };
      setUploads((rows) => [fresh, ...rows].slice(0, 12));
      try {
        patchUpload(key, { state: "uploading", sent: 0 });
        const start = await api<ChunkReply & { chunkSize: number }>("/gdrive/uploads", {
          method: "POST",
          body: { name: file.name, size: file.size, mimeType: file.type || "application/octet-stream" },
        });
        if (start.done && start.file) {
          patchUpload(key, { state: "done", sent: file.size, url: start.file.url });
          continue;
        }
        const chunkSize = Math.max(256 * 1024, start.chunkSize || status?.chunkSize || 4 * 1024 * 1024);
        let offset = start.offset || 0;
        let finished = false;
        while (!finished) {
          if (offset >= file.size) break;
          const end = Math.min(file.size, offset + chunkSize);
          const piece = file.slice(offset, end);
          const base = offset;
          const reply = await putChunk(start.uploadId, offset, piece, (loaded) => {
            patchUpload(key, { sent: Math.min(file.size, base + loaded) });
          });
          if (reply.offset <= offset && !reply.done) {
            throw new Error("Google Drive did not accept that part of the file. Check the internet connection and try again.");
          }
          offset = reply.offset;
          patchUpload(key, { sent: Math.min(file.size, offset) });
          if (reply.done) {
            finished = true;
            patchUpload(key, { state: "done", sent: file.size, url: reply.file?.url });
          }
        }
        if (!finished) {
          patchUpload(key, { state: "done", sent: file.size });
        }
      } catch (err) {
        patchUpload(key, { state: "error", error: messageOf(err, "The upload did not finish. Try again.") });
      }
    }
    setUploading(false);
  }

  const folder = status?.folder ?? null;
  const configured = Boolean(status?.configured);
  const connected = Boolean(status?.connected);
  const readyToUpload = connected && Boolean(folder);
  const webRedirect = status?.redirectUris?.web || `${window.location.origin}/api/v1/gdrive/callback`;
  const loopbackRedirect = status?.redirectUris?.loopback || "http://127.0.0.1:8788/api/v1/gdrive/callback";

  return (
    <div className="page gdrive-page">
      <header className="page-head">
        <div>
          <span className="eyebrow">Cloud storage</span>
          <h1>Google Drive</h1>
          <p>
            Aurora finds the folder called <strong>{status?.folderName ?? "CHILLDRIVE"}</strong> in your Google Drive and uploads
            files from this page straight into it. Your Google password is entered on Google's own page, never here.
          </p>
        </div>
        <div className="page-actions">
          <Badge tone={connected && folder ? "ok" : connected ? "warn" : "warn"} dot>
            {connected && folder ? "Connected" : connected ? "Signed in" : configured ? "Not connected" : "Setup needed"}
          </Badge>
        </div>
      </header>

      {loadError ? (
        <Callout tone="danger" title="Google Drive status unavailable">
          {loadError}
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-sm" onClick={() => void load()}><Icon name="refresh" size={14} /> Try again</button>
          </div>
        </Callout>
      ) : null}

      {notice ? (
        <Callout tone={notice.tone} title={notice.tone === "danger" ? "That did not work" : notice.tone === "warn" ? "Check this" : undefined}>
          {notice.text}
        </Callout>
      ) : null}

      {status ? (
        <Callout tone={connected && folder ? "info" : "warn"} title={connected && folder ? "Drive is ready" : "Drive status"}>
          {status.message}
        </Callout>
      ) : null}

      {!configured && status ? (
        <section className="glass panel stack gdrive-setup">
          <div className="card-head">
            <div>
              <span className="label">One-time setup</span>
              <h2>Create your Google OAuth client</h2>
            </div>
            <Icon name="key" size={19} />
          </div>
          <p className="small muted">
            Aurora is self-hosted, so it cannot ship a Google client of its own for your account. You create one free OAuth
            client in Google Cloud (about five minutes, once) and paste its two values below. The Client Secret stays on the
            Pi and is never shown again.
          </p>
          <ol className="gdrive-steps">
            <li>
              <strong>Open Google Cloud Console.</strong>
              <span>Go to <a href="https://console.cloud.google.com/" target="_blank" rel="noreferrer">console.cloud.google.com</a> and pick or create a project.</span>
            </li>
            <li>
              <strong>Enable the Google Drive API.</strong>
              <span>APIs &amp; Services → Library → search for Google Drive API → Enable.</span>
            </li>
            <li>
              <strong>Set up the OAuth consent screen.</strong>
              <span>Choose External, add your own Gmail as a test user, and add the scope .../auth/drive. Then set Publishing status to In production so the sign-in does not expire after 7 days. Google shows an "unverified app" warning; for your own account click Advanced → Go to app.</span>
            </li>
            <li>
              <strong>Create the OAuth client ID.</strong>
              <span>Credentials → Create credentials → OAuth client ID. Choose Web application and add this Authorized redirect URI exactly:</span>
              <div className="gdrive-uri">
                <code className="mono">{webRedirect}</code>
                <button className="btn btn-sm" onClick={() => void copy(webRedirect)}><Icon name="copy" size={13} /> Copy</button>
              </div>
              <span className="tiny faint">
                Or choose Desktop app instead. That needs no redirect list; Aurora then uses {loopbackRedirect} and you paste the link after sign-in.
              </span>
            </li>
            <li>
              <strong>Paste the Client ID and Client Secret here.</strong>
              <span>Then press Save, press Connect Google Drive, and sign in with your Google account.</span>
            </li>
          </ol>
          <div className="gdrive-form">
            <label>
              <span className="label">Client ID</span>
              <input
                type="text"
                value={clientId}
                onChange={(event) => setClientId(event.target.value)}
                placeholder="123456-abc.apps.googleusercontent.com"
                autoComplete="off"
                spellCheck={false}
              />
            </label>
            <label>
              <span className="label">Client Secret</span>
              <input
                type="password"
                value={clientSecret}
                onChange={(event) => setClientSecret(event.target.value)}
                placeholder="GOCSPX-…"
                autoComplete="off"
              />
            </label>
            <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
              <button className="btn btn-primary" onClick={() => void saveClient()} disabled={savingClient || !clientId.trim() || !clientSecret.trim()}>
                <Icon name={savingClient ? "refresh" : "save"} size={15} className={savingClient ? "spin" : undefined} />
                {savingClient ? "Saving…" : "Save OAuth client"}
              </button>
              <span className="tiny faint">Saved on this Pi, owner-only. Never sent anywhere except Google.</span>
            </div>
          </div>
        </section>
      ) : null}

      {configured && !connected && status ? (
        <section className="glass panel stack gdrive-connect">
          <div className="card-head">
            <div>
              <span className="label">Step 2</span>
              <h2>Connect Google Drive</h2>
            </div>
            <Icon name="cloud" size={19} />
          </div>
          {status.needsReauth ? (
            <Callout tone="warn">Your earlier Google sign-in expired. Press Connect Google Drive to sign in again.</Callout>
          ) : (
            <p className="small muted">
              Sign in with the Google account that has your {status.folderName} folder. Aurora asks for Drive access so it can
              find the folder and upload files into it.
            </p>
          )}
          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
            <button className="btn btn-primary" onClick={() => void startConnect("auto")} disabled={connecting !== ""}>
              <Icon name={connecting === "auto" ? "refresh" : "cloud"} size={15} className={connecting === "auto" ? "spin" : undefined} />
              {connecting === "auto" ? "Starting…" : "Connect Google Drive"}
            </button>
            <button className="btn" onClick={() => setShowDesktop((open) => !open)} aria-expanded={showDesktop}>
              <Icon name="monitor" size={15} /> Desktop app client?
            </button>
            <button className="btn btn-ghost btn-sm" onClick={() => setShowSetup((open) => !open)}>
              {showSetup ? "Hide OAuth client" : "Change OAuth client"}
            </button>
          </div>
          <p className="tiny faint">
            Using the Web application client from the setup steps? The button opens Google and returns to Aurora by itself.
            Redirect address: <code className="mono">{webRedirect}</code>
          </p>

          {authLink ? (
            <Callout tone="warn" title="Sign-in tab">
              If no tab opened, <a href={authLink} target="_blank" rel="noreferrer">open the Google sign-in page</a>.{" "}
              {authMode === "auto"
                ? "After you approve, Google sends you back to Aurora and this page updates by itself."
                : "After you approve, the browser may show a page that cannot be reached. Copy the whole address from the address bar and paste it below."}
            </Callout>
          ) : null}

          {showDesktop ? (
            <div className="gdrive-desktop stack">
              <p className="small muted">
                This uses a <strong>Desktop app</strong> OAuth client. Aurora uses the return address{" "}
                <code className="mono">{loopbackRedirect}</code>, which Google allows for installed apps without any setup.
              </p>
              <div className="row wrap" style={{ gap: 8 }}>
                <button className="btn" onClick={() => void startConnect("loopback")} disabled={connecting !== ""}>
                  <Icon name={connecting === "loopback" ? "refresh" : "external"} size={15} className={connecting === "loopback" ? "spin" : undefined} />
                  {connecting === "loopback" ? "Starting…" : "Open Google sign-in (Desktop app)"}
                </button>
              </div>
              {authMode === "loopback" && authLink ? (
                <>
                  <label>
                    <span className="label">Paste the address from the browser after approving</span>
                    <input
                      type="text"
                      value={pastedLink}
                      onChange={(event) => setPastedLink(event.target.value)}
                      placeholder="http://127.0.0.1:8788/api/v1/gdrive/callback?code=…&state=…"
                      spellCheck={false}
                      autoComplete="off"
                    />
                  </label>
                  <div className="row wrap" style={{ gap: 8 }}>
                    <button className="btn btn-primary" onClick={() => void finishPasted()} disabled={completing || !pastedLink.trim()}>
                      <Icon name={completing ? "refresh" : "check"} size={15} className={completing ? "spin" : undefined} />
                      {completing ? "Finishing…" : "Finish sign-in"}
                    </button>
                  </div>
                </>
              ) : null}
            </div>
          ) : null}

          {showSetup ? (
            <div className="gdrive-form stack">
              <div className="divider" />
              <p className="small muted">
                Replace the saved OAuth client. Redirect address for a Web application client:{" "}
                <code className="mono">{webRedirect}</code>
              </p>
              <div className="gdrive-form-grid">
                <label>
                  <span className="label">Client ID</span>
                  <input type="text" value={clientId} onChange={(event) => setClientId(event.target.value)} autoComplete="off" spellCheck={false} />
                </label>
                <label>
                  <span className="label">Client Secret</span>
                  <input type="password" value={clientSecret} onChange={(event) => setClientSecret(event.target.value)} placeholder="Enter the secret to replace it" autoComplete="off" />
                </label>
              </div>
              <div className="row wrap" style={{ gap: 8 }}>
                <button className="btn btn-primary btn-sm" onClick={() => void saveClient()} disabled={savingClient || !clientId.trim() || !clientSecret.trim()}>
                  <Icon name={savingClient ? "refresh" : "save"} size={14} className={savingClient ? "spin" : undefined} />
                  {savingClient ? "Saving…" : "Save OAuth client"}
                </button>
                <button className="btn btn-sm btn-ghost" onClick={() => setShowSetup(false)}>Cancel</button>
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      {configured && connected && status ? (
        <>
          <div className="grid grid-2 gdrive-grid">
            <section className={`glass panel gdrive-folder ${folder ? "is-found" : "is-missing"}`}>
              <div className="card-head">
                <div>
                  <span className="label">Destination folder</span>
                  <h2>{folder ? folder.name : `${status.folderName} not found`}</h2>
                </div>
                <Badge tone={folder ? "ok" : "warn"} dot>{folder ? "Found" : "Missing"}</Badge>
              </div>
              {folder ? (
                <>
                  <div className="gdrive-folder-row">
                    <span className="gdrive-folder-ico"><Icon name="folder" size={22} /></span>
                    <div className="grow">
                      <strong>Google Drive → {folder.name}</strong>
                      <span className="tiny faint mono">Folder ID {folder.id}</span>
                    </div>
                    <a className="btn btn-sm" href={folder.url} target="_blank" rel="noreferrer">
                      Open in Drive <Icon name="arrowUpRight" size={13} />
                    </a>
                  </div>
                  <p className="small muted">Every file you upload on this page is saved inside this folder.</p>
                </>
              ) : (
                <Callout tone="warn" title={`No folder named ${status.folderName}`}>
                  {status.folderError || `Create a folder called ${status.folderName} in Google Drive, then search again.`}
                </Callout>
              )}
              <div className="row wrap gdrive-folder-actions" style={{ gap: 8 }}>
                <button className="btn btn-sm" onClick={() => void findFolder()} disabled={finding}>
                  <Icon name={finding ? "refresh" : "search"} size={14} className={finding ? "spin" : undefined} />
                  {finding ? "Searching…" : `Find ${status.folderName} again`}
                </button>
                {status.folderCheckedAt ? <span className="tiny faint">Checked {relative(status.folderCheckedAt)}</span> : null}
              </div>
            </section>

            <section className="glass panel gdrive-account">
              <div className="card-head">
                <div>
                  <span className="label">Google account</span>
                  <h2>{status.account?.email || "Connected"}</h2>
                </div>
                <Badge tone="ok" dot>Signed in</Badge>
              </div>
              <dl className="kv">
                <dt>Account</dt><dd>{status.account?.name || status.account?.email || "Google account"}</dd>
                <dt>Connected</dt><dd>{status.connectedAt ? relative(status.connectedAt) : "—"}</dd>
                <dt>Folder</dt><dd>{folder ? folder.name : "Not found yet"}</dd>
                <dt>Access</dt><dd>Drive (find folders and upload files)</dd>
              </dl>
              <div className="row wrap" style={{ gap: 8, marginTop: 12 }}>
                <button className="btn btn-sm btn-danger" onClick={() => void disconnect()} disabled={connecting !== ""}>
                  <Icon name="logout" size={14} /> Disconnect Google Drive
                </button>
              </div>
            </section>
          </div>

          <section className="glass panel gdrive-upload">
            <div className="card-head">
              <div>
                <span className="label">Upload</span>
                <h2>Send files to {folder ? folder.name : status.folderName}</h2>
              </div>
              <Icon name="upload" size={19} />
            </div>
            {!readyToUpload ? (
              <Callout tone="warn" title={`${status.folderName} was not found`}>
                Aurora will not upload anywhere else. Create the folder in Google Drive, press Find {status.folderName} again above, then come back here.
              </Callout>
            ) : (
              <>
                <p className="small muted">
                  Pick one or more files. Large files are sent in {(status.chunkSize / (1024 * 1024)).toFixed(0)} MB pieces and
                  the bar shows how much Google Drive has accepted. Keep this page open until each file says Uploaded.
                </p>
                <input
                  ref={fileInput}
                  type="file"
                  multiple
                  style={{ display: "none" }}
                  onChange={(event) => void handleFiles(event.target.files)}
                />
                <div className="row wrap" style={{ gap: 10, alignItems: "center", marginTop: 10 }}>
                  <button className="btn btn-primary" onClick={() => fileInput.current?.click()} disabled={uploading}>
                    <Icon name={uploading ? "refresh" : "upload"} size={15} className={uploading ? "spin" : undefined} />
                    {uploading ? "Uploading…" : "Choose files"}
                  </button>
                  <span className="tiny faint">Destination: Google Drive → {folder?.name ?? status.folderName}</span>
                </div>
                {uploads.length ? (
                  <div className="gdrive-uploads">
                    {uploads.map((row) => {
                      const pct = row.size > 0 ? Math.min(100, (row.sent / row.size) * 100) : row.state === "done" ? 100 : 0;
                      return (
                        <div className={`gdrive-upload-row ${row.state}`} key={row.key}>
                          <span className="gdrive-upload-ico">
                            <Icon name={row.state === "done" ? "check" : row.state === "error" ? "alert" : "file"} size={16} />
                          </span>
                          <div className="grow">
                            <div className="row between wrap" style={{ gap: 8 }}>
                              <strong className="truncate">{row.name}</strong>
                              <span className="tiny faint mono">
                                {row.state === "done"
                                  ? `${bytes(row.size)} · Uploaded`
                                  : row.state === "error"
                                    ? "Failed"
                                    : `${bytes(row.sent)} of ${bytes(row.size)} · ${Math.round(pct)}%`}
                              </span>
                            </div>
                            {row.state !== "error" ? (
                              <Bar value={pct} tone={row.state === "done" ? "accent" : "accent"} label={`${row.name} upload progress`} />
                            ) : null}
                            {row.state === "error" ? <p className="small gdrive-upload-error">{row.error}</p> : null}
                            {row.state === "done" ? (
                              <p className="tiny faint">
                                Saved in {folder?.name ?? status.folderName}.{" "}
                                {row.url ? <a href={row.url} target="_blank" rel="noreferrer">Open in Google Drive ↗</a> : null}
                              </p>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="tiny faint" style={{ marginTop: 12 }}>No uploads in this session yet.</p>
                )}
              </>
            )}
          </section>
        </>
      ) : null}

      {loading && !status ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center" }}>
          <Icon name="refresh" size={16} className="spin" />
          <span className="small muted">Reading Google Drive status…</span>
        </div>
      ) : null}

      <Callout title="Where your Google details live">
        The OAuth Client ID, Client Secret and Google sign-in token are stored only on this Pi in{" "}
        <code className="mono">/var/lib/aurora/gdrive</code> with owner-only file permissions. They are never returned to the
        browser and never sent anywhere except Google. Press Disconnect at any time to remove the sign-in.
      </Callout>
    </div>
  );
}
