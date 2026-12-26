# Aurora remote access (Cloudflare tunnel)

Aurora is built for a trusted home network with no login. To reach it from
mobile data, put a Cloudflare tunnel in front of it and give Aurora a remote
key. Requests that arrive through Cloudflare must carry that key. Requests on
the home Wi-Fi/LAN stay exactly as they are.

## Remote Access page in Aurora (1.0.16)

Open **System -> Remote Access** (`#/remote-access`) on the Pi's home network.
The page shows whether remote access is On, Off or Not set up, the Worker
address, the remote key (Show/Copy), and whether `aurora-tunnel.service` is
active.

- **Not set up:** the Cloudflare Worker and KV store are created once with
  `cloudflare-tunnel.sh` (below or with `--worker-only` from any Linux
  machine). Then type the Worker URL and remote key in the page and press
  **Save and turn on**. The page does not ask for a Cloudflare API token.
- **Turn off remote access:** creates `/var/lib/aurora/remote-access.off` and
  runs `/usr/local/sbin/aurora-remote` through one narrow sudo rule. Remote
  requests get `503 remote_disabled` at once; the home network keeps working.
- **Turn on remote access:** removes the off file and runs the helper again.
  It needs only the saved Worker URL and remote key, never the Cloudflare API
  token.
- **Remote key and pairing:** **Open Chronicle pairing** opens the Chronicle
  page. **Remote sign-in page** opens `/remote-login`; type the remote key once
  in Chrome or any browser there. Chronicle pairs on the home Wi-Fi and gets
  the address and key automatically, or type them in Chronicle ->
  Settings -> Remote access.

Files and token handling:

- `/var/lib/aurora/remote-access.json` stores only `url`, `key`, `provider`
  and `updatedAt`. It is written mode 0600 (or 0640 root:aurora by the setup
  script) and is readable only by root and the `aurora` service user.
- `/var/lib/aurora/remote-access.off` exists while remote access is off.
- `/usr/local/sbin/aurora-remote` is root-owned and is the only command the
  API may run with sudo for remote access. It reads the saved URL/key, installs
  `cloudflared` if needed, writes `/usr/local/sbin/aurora-tunnel-run` and
  `aurora-tunnel.service`, and starts or stops the tunnel.
- The Cloudflare API token is used only by `cloudflare-tunnel.sh` to create or
  update the Worker and KV store. It is not written to disk by that script or
  by Aurora. After setup the Pi does not need the token.

## What you need

One of these:

1. **No domain (recommended).** A Cloudflare API token from the same account
   that owns `dualcore-catalogue.dualcore-connect.workers.dev`.
   Create it at Cloudflare dashboard -> My Profile -> API Tokens -> Create Token
   -> Custom token with:
   - Account -> Workers Scripts -> Edit
   - Account -> Workers KV Storage -> Edit
   - Account -> Account Settings -> Read (or Account: Read)

   The script finds the account and its `workers.dev` subdomain itself, or you
   can pass `--account-id`. It deploys a small Worker named `aurora-home`
   (not `dualcore-catalogue`, which is left alone) and a KV store
   `aurora-home-kv`. The stable address is
   `https://aurora-home.<your-subdomain>.workers.dev`.

2. **A domain on Cloudflare.** Create a tunnel in Zero Trust -> Networks ->
   Tunnels, add a Public Hostname pointing at `http://localhost:8788`, then
   copy the tunnel token and use named tunnel mode.

## Worker mode (no domain)

On the Pi, from the unzipped release folder:

From the Pi (or any Linux machine for Worker-only mode):

```bash
# On the Pi: creates the Worker/KV and also configures the tunnel service.
sudo CF_API_TOKEN=<CLOUDFLARE_API_TOKEN> bash deploy/cloudflare-tunnel.sh --account-id <ACCOUNT_ID>

# Worker-only mode from anywhere: creates only Worker + KV, prints URL and key.
CF_API_TOKEN=<CLOUDFLARE_API_TOKEN> bash deploy/cloudflare-tunnel.sh --worker-only --account-id <ACCOUNT_ID>
```

Worker-only mode touches only the Worker `aurora-home` and KV namespace
`aurora-home-kv` (one key: `target`). It does not touch update buckets, other
Workers or update files. Afterwards, use the Remote Access page on the Pi with
the printed Worker URL and remote key; no token is needed there.

The script:

- installs `cloudflared` (arm64/armhf/amd64)
- deploys/updates the Worker `aurora-home` with the remote key
- creates a random remote key and writes it to
  `/var/lib/aurora/remote-access.json` and a systemd drop-in for `aurora-api`
- starts `aurora-tunnel.service`: `cloudflared` opens a quick tunnel to
  `http://127.0.0.1:8788` and publishes the current tunnel URL to the Worker,
  so the `workers.dev` address never changes even if the quick tunnel URL does
- restarts Aurora and prints the address and key

## Named tunnel mode (a Cloudflare domain)

```bash
sudo bash deploy/cloudflare-tunnel.sh --tunnel-token <TUNNEL_TOKEN> --url https://aurora.example.com
```

Cloudflare routes that hostname to `http://localhost:8788`; Aurora enforces the
same remote key on every tunnel request.

## What the key protects

- Chronicle sends `X-Aurora-Key: <key>` on every request.
- A browser that opens the https address gets a small login page once; the key
  is stored in an HttpOnly cookie for that browser.
- Without the key, API calls get HTTP 401 and web pages get the login page.
- If the key is not configured, tunnel requests get HTTP 503 (never open).

Local LAN requests (no `cf-ray` / `cf-connecting-ip` / `X-Aurora-Remote`
header) do not need the key.

## Phone setup

- Pair on the home Wi-Fi as before. Aurora 1.0.12 sends `remoteUrl` and
  `remoteKey` in the pairing reply, and Chronicle 1.2.3 saves them.
- Or type them once in Chronicle: Settings -> Remote access -> Remote address
  and Remote key -> Save remote access. Remote address must start with
  `https://`.
- At home Chronicle uses the local address; on mobile data it uses the remote
  address. The Home and Settings cards show "Local (home network)" or
  "Remote (internet)". If one address fails, Chronicle tries the other.

## Seeing each other's uploads

- Aurora Vault shows `<drive>/Chronicle/` (Chronicle app uploads) because the
  drive root is the Vault.
- Chronicle lists photos and videos already on the Aurora drives (files
  uploaded through the Aurora web Vault, including the drive root): they are
  indexed with id prefix `drv-` and `origin: "aurora"`. No real file is moved
  or copied. Emptying Chronicle's trash removes only the index entry for such
  items, never the original.

## Useful checks on the Pi

```bash
systemctl status aurora-api aurora-tunnel --no-pager
curl -s http://127.0.0.1:8788/api/v1/remote-access
cat /var/lib/aurora/remote-access.json
sudo journalctl -u aurora-tunnel -n 50 --no-pager
sudo journalctl -u aurora-tunnel -n 50 --no-pager
```

The key and address are on Aurora's Remote Access page and the Chronicle page (Remote access card). The Worker forwards the WebSocket terminal upgrade and passes the client IP in `x-aurora-client-ip`.
