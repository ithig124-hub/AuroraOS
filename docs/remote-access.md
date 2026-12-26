# Aurora remote access (Cloudflare tunnel)

Aurora is built for a trusted home network with no login. To reach it from
mobile data, put a Cloudflare tunnel in front of it and give Aurora a remote
key. Requests that arrive through Cloudflare must carry that key. Requests on
the home Wi-Fi/LAN stay exactly as they are.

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

```bash
sudo bash deploy/cloudflare-tunnel.sh --api-token <CLOUDFLARE_API_TOKEN>
```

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
curl -s http://127.0.0.1:8788/api/v1/status/remote
cat /var/lib/aurora/remote-access.json
sudo journalctl -u aurora-tunnel -n 50 --no-pager
```

The key and address are also on Aurora's Chronicle page (Remote access card).
