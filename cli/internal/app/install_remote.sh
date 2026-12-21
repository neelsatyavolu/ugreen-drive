# Runs on the NAS as root, started by `ugd install` over SSH (see commands_install.go).
# Arguments: KEY=VALUE pairs (no secrets). Stdin: the tunnel token on one line (may be empty).
# Progress goes to stdout as "UGD <step> <ok|warn|fail|info> <message>" lines; the CLI
# reads them. Set UGD_ROOT to run against a fake filesystem in tests.
set -u

R="${UGD_ROOT:-}"
MODE=install PROJECT_PATH="" IMAGE="" PUBLIC_URL="" UGOS_URL="" DRIVE_NAME="" TZ_NAME="" PORT=8790
for kv in "$@"; do
  case "$kv" in
    mode=*) MODE="${kv#*=}" ;;
    path=*) PROJECT_PATH="${kv#*=}" ;;
    image=*) IMAGE="${kv#*=}" ;;
    public_url=*) PUBLIC_URL="${kv#*=}" ;;
    ugos_url=*) UGOS_URL="${kv#*=}" ;;
    name=*) DRIVE_NAME="${kv#*=}" ;;
    tz=*) TZ_NAME="${kv#*=}" ;;
    port=*) PORT="${kv#*=}" ;;
  esac
done
IFS= read -r TUNNEL_TOKEN || true

say() { printf 'UGD %s %s %s\n' "$1" "$2" "$3"; }
die() { say "$1" fail "$2"; exit 1; }

# Preflight ----------------------------------------------------------------------
[ -d "$R/ugreen" ] || say nas warn "This doesn't look like UGOS Pro (no /ugreen folder). Carrying on."
command -v docker >/dev/null 2>&1 || die docker "Docker isn't installed. Install it from the UGOS App Center, then run this again."
docker info >/dev/null 2>&1 || die docker "Docker is installed but not running. Open the Docker app in UGOS once, then run this again."
docker compose version >/dev/null 2>&1 || die docker "Docker Compose is missing. Update the Docker app in UGOS, then run this again."
say docker ok "$(docker --version | sed 's/,.*//')"

case "$PROJECT_PATH" in
  /volume[0-9]*/*) ;;
  *) die path "The project folder must be on a storage volume, like /volume1/docker/ugreen-drive." ;;
esac
VOL="/$(printf '%s' "$PROJECT_PATH" | cut -d/ -f2)"
[ -d "$R$VOL" ] || die path "$VOL doesn't exist. Create a storage pool and volume in UGOS first."

VOLUMES=""
for v in "$R"/volume[0-9]*; do
  [ -d "$v" ] || continue
  VOLUMES="$VOLUMES ${v#"$R"}"
done
say volumes ok "Shares on:$VOLUMES"

EXISTING=""
if docker inspect ugreen-drive >/dev/null 2>&1; then
  EXISTING=1
  say existing info "ugreen-drive is already installed; updating it and keeping its settings."
elif ss -ltn 2>/dev/null | awk '{print $4}' | grep -q "[:.]$PORT\$"; then
  die port "Something else on the NAS already uses port $PORT."
fi

[ "$MODE" = check ] && { say check ok "Ready to install."; exit 0; }

# Files --------------------------------------------------------------------------
umask 077
mkdir -p "$R$PROJECT_PATH/config" || die files "Couldn't create $PROJECT_PATH."
COMPOSE="$R$PROJECT_PATH/compose.yaml"
ENVF="$R$PROJECT_PATH/.env"

new_compose() {
  cat <<EOF
# Written by "ugd install". Settings live in .env next to this file and in the drive's
# Settings page; running "ugd install" again updates the image and keeps both.
services:
  ugreen-drive:
    image: $IMAGE
    container_name: ugreen-drive
    restart: unless-stopped
    network_mode: host
    env_file: .env
    volumes:
EOF
  for v in $VOLUMES; do printf '      - %s:/data%s\n' "$v" "$v"; done
  cat <<'EOF'
      - /home:/data/home:rslave
      - /etc/passwd:/etc/passwd:ro
      - /etc/group:/etc/group:ro
      - /etc:/host-etc:ro
      - ./config:/config
    cap_add:
      - SETUID
      - SETGID
EOF
}
new_compose > "$COMPOSE.new"
if [ -f "$COMPOSE" ] && ! cmp -s "$COMPOSE" "$COMPOSE.new"; then
  cp "$COMPOSE" "$COMPOSE.bak-$(date +%Y%m%d%H%M%S)"
  say files info "Saved the old compose.yaml as a .bak file."
fi
mv "$COMPOSE.new" "$COMPOSE"

# .env: keep every line we don't set, replace the ones we do.
set_env() { # KEY VALUE (skipped when VALUE is empty)
  [ -n "$2" ] || return 0
  grep -v "^$1=" "$ENVF" > "$ENVF.tmp" 2>/dev/null || true
  printf "%s='%s'\n" "$1" "$2" >> "$ENVF.tmp"
  mv "$ENVF.tmp" "$ENVF"
}
touch "$ENVF"
set_env DRIVE_NAME "$DRIVE_NAME"
set_env TZ "$TZ_NAME"
set_env PUBLIC_BASE_URL "$PUBLIC_URL"
set_env UGOS_ADMIN_PATH "$UGOS_URL"
set_env TUNNEL_TOKEN "$TUNNEL_TOKEN"
set_env SETUP_DONE 1
chmod 600 "$ENVF"
# A rerun without --public-url keeps (and checks) the saved address.
[ -n "$PUBLIC_URL" ] || PUBLIC_URL="$(sed -n "s/^PUBLIC_BASE_URL='\(.*\)'\$/\1/p" "$ENVF" | tail -1)"
[ -z "$PUBLIC_URL" ] || say public_url info "$PUBLIC_URL"
say files ok "Wrote $PROJECT_PATH/compose.yaml and .env"

# Tunnel buffers -----------------------------------------------------------------
# cloudflared speaks QUIC, which wants 7.5 MB UDP socket buffers; UGOS caps them
# at 4 MB, which held remote downloads to about 22 MiB/s per stream. Raise the
# cap (never lower it) now and on every boot. The container uses the host
# network, so the host setting is what cloudflared gets.
UDP_BUF=7500000
raised=""; persist=""; vals=""
for key in rmem_max wmem_max; do
  f="$R/proc/sys/net/core/$key"
  cur="$(cat "$f" 2>/dev/null || echo 0)"
  if [ "$cur" -lt "$UDP_BUF" ] 2>/dev/null; then
    echo "$UDP_BUF" > "$f" 2>/dev/null && raised="$raised net.core.$key"
    cur=$UDP_BUF
  fi
  # A cap that's exactly ours was raised by us (this run, an earlier one, or by
  # hand): save it so a reboot doesn't drop back to UGOS's 4 MB. Never save a
  # lower value than the one in use.
  [ "$cur" -le "$UDP_BUF" ] 2>/dev/null && persist=1
  vals="$vals
net.core.$key = $cur"
done
conf="$R/etc/sysctl.d/90-ugreen-drive-tunnel.conf"
want="# Set by ugd install: UDP buffers for the Cloudflare tunnel (QUIC).$vals"
if [ -n "$persist" ] && [ "$(cat "$conf" 2>/dev/null)" != "$want" ]; then
  if mkdir -p "$R/etc/sysctl.d" && printf '%s\n' "$want" > "$conf"; then
    say buffers ok "UDP buffers for the tunnel:${raised:- already} raised, kept after reboot"
  else
    say buffers warn "Raised UDP buffers until the next reboot (couldn't write /etc/sysctl.d)"
  fi
fi

# Start --------------------------------------------------------------------------
cd "$R$PROJECT_PATH" || die files "Couldn't open $PROJECT_PATH."
say pull info "Downloading $IMAGE (a minute or two the first time)"
out="$(docker compose -p ugreen-drive pull -q 2>&1)" \
  || die pull "Couldn't download $IMAGE ($(printf '%s' "$out" | tail -1)). Check the NAS's internet connection."
out="$(docker compose -p ugreen-drive up -d --remove-orphans 2>&1)" \
  || die start "The container didn't start ($(printf '%s' "$out" | tail -1)). See: sudo docker logs ugreen-drive"
say start ok "Container started"

local_id=""
i=0
while [ $i -lt 60 ]; do
  body="$(curl -fsS -m 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null)" && break
  i=$((i + 1)); sleep 2
done
case "$body" in
  *'"ok"'*) ;;
  *) die health "The drive didn't answer on port $PORT. See: sudo docker logs ugreen-drive" ;;
esac
local_id="$(printf '%s' "$body" | sed -n 's/.*"drive" *: *"\([^"]*\)".*/\1/p')"
LAN_IP="$(ip route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
say health ok "http://${LAN_IP:-<NAS-IP>}:$PORT"
say lan_url info "http://${LAN_IP:-<NAS-IP>}:$PORT"

# Away from home -------------------------------------------------------------------
[ -n "$PUBLIC_URL" ] || { say public info "No public address: the drive works on the home network only."; exit 0; }
i=0
while [ $i -lt 30 ]; do
  pub="$(curl -fsS -m 5 "$PUBLIC_URL/api/health" 2>/dev/null || true)"
  case "$pub" in *"\"$local_id\""*) say public ok "$PUBLIC_URL reaches this drive."; exit 0 ;; esac
  i=$((i + 1)); sleep 3
done
# The image has no pgrep; docker top lists the container's processes from the NAS side.
if docker top ugreen-drive -o args 2>/dev/null | grep -q 'cloudflared tunnel'; then
  say public warn "The tunnel is running, but $PUBLIC_URL doesn't reach this drive yet. In Cloudflare, check that the tunnel's public hostname points to http://localhost:$PORT and that no other site uses that address."
else
  say public warn "$PUBLIC_URL doesn't reach this drive and the tunnel isn't running. Check the token, then run ugd install again."
fi
exit 0
