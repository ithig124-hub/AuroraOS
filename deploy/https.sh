#!/usr/bin/env bash
# Optional HTTPS for Aurora: nginx in front, with a local certificate authority.
#
#   sudo bash deploy/https.sh              # for https://<hostname>.local/
#   sudo bash deploy/https.sh homecloud    # or pick another .local name
#   bash deploy/https.sh --status          # why a laptop can or cannot reach it
#   sudo bash deploy/https.sh --revert     # back to plain HTTP on port 8788
#
# Installs nginx and openssl, creates a local CA under /etc/aurora/tls (reused
# on later runs) and issues a server certificate for the .local name, the
# machine host name and every LAN address this device has. Aurora itself moves
# to 127.0.0.1:8788 behind the proxy, the firewall is opened for 443, and the
# interface reports HTTPS in Settings -> About.
#
# Re-running is safe: the CA is kept and the server certificate is reissued.
# --status changes nothing and needs no root, so it can answer "I typed the
# address and my laptop says no HTTPS" with the state of this device.
set -euo pipefail

TLS_DIR=/etc/aurora/tls
SITE=/etc/nginx/sites-available/aurora
SITE_LINK=/etc/nginx/sites-enabled/aurora
# The old plain-HTTP address, kept only to send stale bookmarks to https.
LEGACY_SITE=/etc/nginx/sites-available/aurora-legacy-port
LEGACY_LINK=/etc/nginx/sites-enabled/aurora-legacy-port
DROPIN=/etc/systemd/system/aurora-api.service.d/20-https.conf
PORT=8788
CA_CERT="$TLS_DIR/aurora-ca.crt"
SERVER_CERT="$TLS_DIR/server.crt"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mNOTE:\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
}

REVERT=0
STATUS=0
ARG_NAME=""
for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    --revert) REVERT=1 ;;
    --status) STATUS=1 ;;
    -*) printf 'Unknown option: %s (try --help)\n' "$arg" >&2; exit 2 ;;
    *) ARG_NAME="$arg" ;;
  esac
done

[ "$(uname -s)" = "Linux" ] || fail "This script configures the Linux services; it cannot run on Windows or macOS."

NAME="${ARG_NAME:-${AURORA_TLS_NAME:-$(hostname -s 2>/dev/null || echo homecloud)}}"
case "$NAME" in
  *.*) FQDN="$NAME" ;;
  *)   FQDN="$NAME.local" ;;
esac
LABEL="${FQDN%%.*}"
HOST_SHORT="$(hostname -s 2>/dev/null || echo "$LABEL")"

# Every IPv4 address, not only the first: a laptop may reach this box over
# Wi-Fi while `hostname -I` lists Ethernet first, and a certificate that covers
# one of them is a certificate warning on the other.
# `hostname -I` keeps the primary interface first, which is the address to
# suggest; deduplicating without sorting preserves that order.
LAN_IPS="$(hostname -I 2>/dev/null \
  | tr ' ' '\n' \
  | grep -E '^([0-9]{1,3}\.){3}[0-9]{1,3}$' \
  | grep -v '^127\.' \
  | awk '!/^$/ && !seen[$0]++' || true)"
[ -n "$LAN_IPS" ] || LAN_IPS="127.0.0.1"
LAN_IP="$(printf '%s\n' "$LAN_IPS" | head -n 1)"
IP_SAN="$(printf '%s\n' "$LAN_IPS" | sed 's/^/IP:/' | paste -sd, -)"
# One line for nginx and the messages below; $LAN_IPS keeps its newlines.
LAN_LIST="$(printf '%s\n' $LAN_IPS | paste -sd' ' -)"

# Is anything listening on this port on any address? An nginx that is "active"
# but bound elsewhere (or an uninstalled site) looks exactly like a firewall
# problem from the other side of the room.
listens_on() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltnH 2>/dev/null | awk -v p=":$port\$" '$4 ~ p { f = 1 } END { exit !f }'
  elif command -v netstat >/dev/null 2>&1; then
    netstat -ltn 2>/dev/null | awk -v p=":$port\$" '$4 ~ p { f = 1 } END { exit !f }'
  else
    return 1
  fi
}

# A refusal that arrives after a 30-second timeout, or not at all, is usually
# ufw rather than nginx. https.sh opens 443 when it installs; this reports the
# state for --status and for the closing summary.
firewall_summary() {
  if command -v ufw >/dev/null 2>&1; then
    local ustatus
    ustatus="$(ufw status 2>/dev/null || true)"
    if ! printf '%s' "$ustatus" | grep -q '^Status:'; then
      if [ "$(id -u)" -ne 0 ]; then
        printf '    firewall          ufw state needs root; rerun this check with sudo\n'
        return 0
      fi
    elif printf '%s' "$ustatus" | grep -q '^Status: active'; then
      if printf '%s' "$ustatus" | grep -qE '^443(/tcp)?[[:space:]]+ALLOW'; then
        printf '    firewall          ufw active, 443 allowed\n'
      else
        printf '    firewall          ufw active and 443 NOT allowed -- run: sudo ufw allow 443/tcp\n'
        return 1
      fi
      if printf '%s' "$ustatus" | grep -qE "^$PORT/tcp[[:space:]]+ALLOW"; then
        printf '    firewall          ufw allows %s/tcp, which redirects old links to https\n' "$PORT"
      fi
      return 0
    else
      printf '    firewall          ufw installed but inactive\n'
      return 0
    fi
  fi
  if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    if firewall-cmd --query-service=https >/dev/null 2>&1; then
      printf '    firewall          firewalld active, https allowed\n'
    else
      printf '    firewall          firewalld active and https blocked -- run: sudo firewall-cmd --permanent --add-service=https && sudo firewall-cmd --reload\n'
      return 1
    fi
    return 0
  fi
  printf '    firewall          no active ufw or firewalld on this device\n'
  return 0
}

# Read-only: says what is installed and what a laptop would actually get.
print_status() {
  local problems=0 code resolved

  say "HTTPS status for $FQDN (address(es): $LAN_LIST)"

  if [ -f "$DROPIN" ]; then
    printf '    proxy drop-in     present, so the API answers on 127.0.0.1:%s only\n' "$PORT"
  else
    printf '    proxy drop-in     absent, so Aurora is on plain HTTP at port %s\n' "$PORT"
  fi

  if systemctl is-active --quiet nginx 2>/dev/null; then
    printf '    nginx             active\n'
  else
    printf '    nginx             NOT running -- nothing answers on 443\n'
    problems=$((problems + 1))
  fi

  if listens_on 443; then
    printf '    listening :443    yes\n'
  else
    printf '    listening :443    no -- an HTTPS request from any device is refused here\n'
    problems=$((problems + 1))
  fi

  # A bookmark saved before HTTPS points at http://<address>:8788/, which used
  # to be Aurora itself. If that address answers with a redirect the bookmark
  # still works; a refusal there looks like "the Pi has no HTTPS".
  if [ -f "$LEGACY_LINK" ]; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://$LAN_IP:$PORT/" 2>/dev/null || true)"
    case "$code" in
      301|302|307|308) printf '    :%s redirect    yes, old links reach https\n' "$PORT" ;;
      '') printf '    :%s redirect    not answering -- old bookmarks fail here\n' "$PORT" ;;
      *) printf '    :%s redirect    answered %s, not a redirect\n' "$PORT" "$code" ;;
    esac
  else
    printf '    :%s redirect    none, so http://<address>:%s/ is refused (use https:// and no port)\n' "$PORT" "$PORT"
  fi

  if [ -f "$SERVER_CERT" ]; then
    printf '    certificate       expires %s\n' \
      "$(openssl x509 -noout -enddate -in "$SERVER_CERT" 2>/dev/null | cut -d= -f2)"
    printf '    covers            %s\n' \
      "$(openssl x509 -noout -ext subjectAltName -in "$SERVER_CERT" 2>/dev/null \
        | sed -n '2,$p' | tr -d ' ' | paste -sd, -)"
  else
    printf '    certificate       missing (%s)\n' "$SERVER_CERT"
    problems=$((problems + 1))
  fi

  firewall_summary || problems=$((problems + 1))

  # The real test: this device's own LAN address, certificate validated against
  # the CA it issued. Loopback with --resolve would pass even when every other
  # device on the network is refused.
  if [ -f "$CA_CERT" ] && [ -f "$SERVER_CERT" ] && listens_on 443; then
    for ip in $LAN_IPS; do
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 6 --cacert "$CA_CERT" \
        "https://$ip/" 2>/dev/null || true)"
      case "$code" in
        200) printf '    https://%-15s 200, certificate valid for this address\n' "$ip" ;;
        ''|000) printf '    https://%-15s no answer -- nginx is not serving this address\n' "$ip"
                problems=$((problems + 1)) ;;
        *) printf '    https://%-15s answered %s, not 200\n' "$ip" "$code"
           problems=$((problems + 1)) ;;
      esac
    done
  fi

  resolved="$(getent hosts "$FQDN" 2>/dev/null | awk 'NR == 1 { print $1 }' || true)"
  if [ -n "$resolved" ]; then
    printf '    %-17s resolves to %s on this device\n' "$FQDN" "$resolved"
  else
    printf '    %-17s does not resolve here, so a laptop probably cannot use that name either\n' "$FQDN"
    printf '    %-17s install mDNS (avahi-daemon) or use the address instead\n' ""
  fi
  if systemctl is-active --quiet avahi-daemon 2>/dev/null; then
    printf '    mDNS (avahi)      active\n'
  else
    printf '    mDNS (avahi)      not running, so .local names are not advertised\n'
  fi

  echo
  if [ "$problems" -eq 0 ]; then
    say "Everything on this device is in place"
    cat <<EOF

  From your laptop:  https://$LAN_IP/
                     https://$FQDN/     (only if that name resolves there)

  A certificate warning is expected on any device that has not trusted the CA
  yet. Copy $CA_CERT over and install it as a trusted root, or click through.
  Note there is no port number any more: http://$LAN_IP:$PORT/ no longer
  reaches Aurora, because the API listens on 127.0.0.1 behind nginx.
EOF
  else
    say "$problems problem(s) above -- fix those before blaming the laptop"
  fi
  if [ -f "$DROPIN" ] && ! grep -q 'AURORA_HTTPS' "$DROPIN" 2>/dev/null; then
    warn "The proxy drop-in does not set AURORA_HTTPS, so Settings may still report HTTP."
  fi
}

if [ "$STATUS" -eq 1 ]; then
  print_status
  exit 0
fi

[ "$(id -u)" -eq 0 ] || fail "Run this with sudo: sudo bash deploy/https.sh"
command -v apt-get >/dev/null || fail "This script expects apt-get (Debian, Ubuntu, Armbian or Raspberry Pi OS)."
systemctl cat aurora-api.service >/dev/null 2>&1 \
  || fail "aurora-api.service is not installed yet; run sudo bash deploy/setup.sh first."

if [ "$REVERT" = 1 ]; then
  say "Removing the HTTPS proxy"
  rm -f "$SITE_LINK" "$SITE" "$LEGACY_LINK" "$LEGACY_SITE" "$DROPIN"
  systemctl daemon-reload
  systemctl restart aurora-api || true
  if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
    systemctl reload nginx || true
  fi
  say "Aurora is back on plain HTTP at the device address, port $PORT."
  echo "    Certificates were left in $TLS_DIR; delete that folder to remove them."
  echo "    Remove the CA from your devices' trust stores separately."
  [ -n "$IP_SAN" ] && echo "    If ufw is active, reopen the port: sudo ufw allow $PORT/tcp"
  exit 0
fi

say "Installing nginx and openssl"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq nginx openssl ca-certificates

[ -f /etc/nginx/nginx.conf ] || fail "nginx is installed but /etc/nginx/nginx.conf is missing."
grep -q 'sites-enabled' /etc/nginx/nginx.conf \
  || fail "This nginx does not include sites-enabled; add that include or wire the config by hand."

install -d -m 700 "$TLS_DIR"

if [ -f "$TLS_DIR/aurora-ca.key" ] && [ -f "$CA_CERT" ]; then
  echo "    Reusing the local CA in $TLS_DIR"
else
  say "Creating a local certificate authority"
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
    -subj "/CN=Aurora Local CA/O=Aurora" \
    -keyout "$TLS_DIR/aurora-ca.key" -out "$CA_CERT" >/dev/null 2>&1
fi
chmod 600 "$TLS_DIR/aurora-ca.key"

# The names a browser might be given, and every address this device holds, so a
# laptop that reaches the box over the other interface still matches.
SAN="DNS:$FQDN,DNS:$LABEL.local,DNS:$HOST_SHORT.local,DNS:localhost,IP:127.0.0.1"
[ -n "$IP_SAN" ] && SAN="$SAN,$IP_SAN"
printf 'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' \
  "$SAN" > "$TLS_DIR/server.ext"

say "Issuing a certificate for $FQDN ($(printf '%s ' $LAN_IPS))"
openssl req -new -newkey rsa:2048 -nodes -sha256 \
  -subj "/CN=$FQDN/O=Aurora" \
  -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr" >/dev/null 2>&1
openssl x509 -req -in "$TLS_DIR/server.csr" \
  -CA "$CA_CERT" -CAkey "$TLS_DIR/aurora-ca.key" -CAcreateserial \
  -days 825 -sha256 -extfile "$TLS_DIR/server.ext" \
  -out "$SERVER_CERT" >/dev/null 2>&1
chmod 600 "$TLS_DIR/server.key"
rm -f "$TLS_DIR/server.csr"

# Let curl and other tools on the Pi trust the CA for local checks.
install -m 0644 "$CA_CERT" /usr/local/share/ca-certificates/aurora-local-ca.crt
command -v update-ca-certificates >/dev/null && update-ca-certificates >/dev/null 2>&1 || true

say "Configuring nginx"
NAMES="$FQDN"
[ "$LABEL.local" = "$FQDN" ] || NAMES="$NAMES $LABEL.local"
install -d -m 755 /etc/nginx/sites-available /etc/nginx/sites-enabled
cat > "$SITE" <<EOF
# Generated by deploy/https.sh — re-run that script instead of editing here.
map \$http_upgrade \$connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80;
    listen [::]:80;
    server_name $NAMES $LAN_LIST;
    return 301 https://\$host\$request_uri;
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name $NAMES $LAN_LIST;

    ssl_certificate     $SERVER_CERT;
    ssl_certificate_key $TLS_DIR/server.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:AuroraTLS:5m;
    ssl_session_timeout 1d;

    # Keep in step with AURORA_MAX_UPLOAD; stream uploads straight through.
    client_max_body_size 20g;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    proxy_request_buffering off;

    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy no-referrer always;
    # No HSTS: this certificate comes from a local CA, and a strict HSTS header
    # would be hard to undo for a name you cannot get a public certificate for.

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
    }
}
EOF

if [ -e /etc/nginx/sites-enabled/default ]; then
  say "Disabling the stock nginx page (restore with: ln -s ../sites-available/default /etc/nginx/sites-enabled/default)"
  rm -f /etc/nginx/sites-enabled/default
fi
ln -sf "$SITE" "$SITE_LINK"

if ! nginx -t >/dev/null 2>&1; then
  rm -f "$SITE_LINK"
  nginx -t || true
  fail "nginx rejected the configuration; Aurora is unchanged."
fi
systemctl enable --now nginx >/dev/null 2>&1
systemctl reload nginx

# Aurora used to answer on http://<address>:8788/. Moving it behind the proxy is
# the one change that breaks something written down: a bookmark, a home-screen
# icon or a typed address still says :8788, and port 8788 now has nothing on the
# LAN, so the browser reports a refused connection. That reads as "the Pi has no
# HTTPS" even though 443 is fine. A tiny server block answers on that address
# and redirects, so the saved link keeps working.
#
# It binds the primary LAN address rather than 0.0.0.0 on purpose: the API holds
# 127.0.0.1:8788, and a wildcard bind would collide with it.
if command -v ip >/dev/null 2>&1 && ip -4 addr show 2>/dev/null | grep -q "inet $LAN_IP/"; then
  say "Keeping http://$LAN_IP:$PORT/ as a redirect to https"
  cat > "$LEGACY_SITE" <<EOF
# Generated by deploy/https.sh — re-run that script instead of editing here.
# Plain HTTP on the pre-HTTPS address, only to forward old links.
server {
    listen $LAN_IP:$PORT;
    server_name $NAMES $LAN_LIST;
    return 301 https://\$host\$request_uri;
}
EOF
  ln -sf "$LEGACY_SITE" "$LEGACY_LINK"
  if ! nginx -t >/dev/null 2>&1; then
    rm -f "$LEGACY_LINK" "$LEGACY_SITE"
    nginx -t >/dev/null 2>&1 || true
    warn "nginx refused the :$PORT redirect; HTTPS is unaffected. Old :$PORT links will be refused."
  else
    systemctl reload nginx || true
    LEGACY_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
      "http://$LAN_IP:$PORT/" 2>/dev/null || true)"
    case "$LEGACY_CODE" in
      301|302|307|308)
        echo "    http://$LAN_IP:$PORT/ -> https://$FQDN/" ;;
      *)
        # The address moved (DHCP) or the bind failed; drop it rather than
        # leave a listener that misleads --status, and keep 443 working.
        rm -f "$LEGACY_LINK" "$LEGACY_SITE"
        systemctl reload nginx || true
        warn "The :$PORT redirect did not answer ($LEGACY_CODE); removed it. Old links must use https and no port." ;;
    esac
  fi
else
  warn "Could not confirm $LAN_IP on this device; skipping the :$PORT redirect. Old links must use https and no port."
fi

# 443 is the port a browser uses and the one a default-deny firewall drops;
# leaving it closed is the usual reason a device "has no HTTPS".
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
  say "Opening 443 in ufw"
  if ufw allow 443/tcp >/dev/null 2>&1; then
    echo "    443/tcp allowed"
  else
    warn "ufw refused the rule; run: sudo ufw allow 443/tcp"
  fi
  if ufw allow "$PORT/tcp" >/dev/null 2>&1; then
    echo "    $PORT/tcp allowed (it redirects to https)"
  fi
elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  say "Opening https in firewalld"
  firewall-cmd --permanent --add-service=https >/dev/null 2>&1 \
    || warn "firewalld refused the rule; run: sudo firewall-cmd --permanent --add-service=https"
  firewall-cmd --reload >/dev/null 2>&1 || true
fi

say "Moving the API behind the proxy"
install -d -m 755 "$(dirname "$DROPIN")"
cat > "$DROPIN" <<EOF
# Added by deploy/https.sh: only nginx on this machine may talk to the API.
[Service]
Environment="AURORA_BIND=127.0.0.1"
Environment="AURORA_HTTPS=1"
EOF
systemctl daemon-reload
systemctl restart aurora-api

for _ in $(seq 1 30); do
  curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS --max-time 3 "http://127.0.0.1:$PORT/api/health" >/dev/null \
  || fail "Aurora did not come back after the restart. Inspect: journalctl -u aurora-api -n 80"

say "Checking that HTTPS answers on this device's own LAN address"
VERIFIED=""
for ip in $LAN_IPS; do
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 --cacert "$CA_CERT" \
    "https://$ip/" 2>/dev/null || true)"
  if [ "$CODE" = "200" ]; then
    printf '    https://%-15s 200, certificate valid\n' "$ip"
    VERIFIED="${VERIFIED:-$ip}"
  else
    printf '    https://%-15s answered %s\n' "$ip" "${CODE:-nothing}"
  fi
done

cat <<EOF

Aurora is now behind HTTPS.

  On this device:   https://$(printf '%s' "${VERIFIED:-$LAN_IP}")/
  On your laptop:   https://$LAN_IP/
                    https://$FQDN/      (only if that name resolves there)

  Type https:// and no port. http://$LAN_IP:$PORT/ now redirects to https;
  the API itself listens on 127.0.0.1:$PORT and nginx is the way in.

Trust the certificate on each device (once):
  Copy $CA_CERT to the device, then install it as a trusted root.
    Windows   double-click -> Install Certificate -> Local Machine -> Trusted Root
    macOS/iOS Keychain or profile -> trust it
    Linux     copy to /usr/local/share/ca-certificates/ and run update-ca-certificates
  The Pi already trusts it; until another device does, the browser shows a
  certificate warning you can click through.

  If a laptop still cannot connect, run this on the Pi to see why:
      bash deploy/https.sh --status
  Undo everything:  sudo bash deploy/https.sh --revert
EOF

if [ -z "$VERIFIED" ]; then
  warn "HTTPS did not answer on any LAN address. Run: bash deploy/https.sh --status"
fi
