#!/usr/bin/env bash
# Sets up or updates Jarvis on an Oracle Cloud Ubuntu server. Safe to run again.
# Usage (as root): server-setup.sh <hostname>     e.g. 140-238-1-2.sslip.io
# deploy.ps1 uploads the code and .env, then runs this.
set -euo pipefail

HOST="${1:?usage: server-setup.sh <hostname>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$(cd "$HERE/../.." && pwd)"

say() { printf '\n==> %s\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root (sudo)." >&2
  exit 1
fi
if [ ! -f "$APP_DIR/.env" ]; then
  echo "Missing $APP_DIR/.env (deploy.ps1 uploads it)." >&2
  exit 1
fi

# ---------------------------------------------------------------- swap (small shapes)
# The free AMD shape has 1 GB of RAM, too little to build the app without swap.
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if [ "$mem_kb" -lt 2000000 ] && ! swapon --show | grep -q .; then
  say "Adding 2 GB of swap (this server has little memory)"
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------------------------------------------------------------- firewall
# Oracle's Ubuntu images reject everything but SSH in iptables. Open 80 and 443 now and in
# the saved rules (edited directly, so Docker's own rules are not saved into the file).
say "Opening ports 80 and 443 in the server firewall"
open_port() {  # proto port
  iptables -C INPUT -p "$1" --dport "$2" -j ACCEPT 2>/dev/null ||
    iptables -I INPUT 1 -p "$1" --dport "$2" -j ACCEPT
}
open_port tcp 80
open_port tcp 443
open_port udp 443
RULES=/etc/iptables/rules.v4
if [ -f "$RULES" ] && ! grep -q -- '--dport 443 -j ACCEPT' "$RULES"; then
  sed -i '/^-A INPUT .*--dport 22 -j ACCEPT/a -A INPUT -p tcp --dport 80 -j ACCEPT\n-A INPUT -p tcp --dport 443 -j ACCEPT\n-A INPUT -p udp --dport 443 -j ACCEPT' "$RULES"
fi

# ---------------------------------------------------------------- docker
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  say "Installing Docker"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y docker.io docker-compose-v2 docker-buildx curl
  systemctl enable --now docker
fi

# ---------------------------------------------------------------- start
say "Building and starting Jarvis for https://$HOST (the first build takes several minutes)"
cd "$HERE"
printf 'JARVIS_HOST=%s\n' "$HOST" > .env
docker compose up -d --build --remove-orphans
docker image prune -f >/dev/null

say "Waiting for Jarvis to report healthy"
cid=$(docker compose ps -q jarvis)
for _ in $(seq 1 60); do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$cid" 2>/dev/null || echo unknown)
  [ "$status" = healthy ] && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$cid")" != true ]; then
    echo "Jarvis stopped. Its log:" >&2
    docker compose logs --tail 40 jarvis >&2
    exit 1
  fi
  sleep 3
done
if [ "$status" != healthy ]; then
  echo "Jarvis did not become healthy (status: $status). Its log:" >&2
  docker compose logs --tail 40 jarvis >&2
  exit 1
fi

say "Checking HTTPS (Caddy fetches the certificate on first use)"
for _ in $(seq 1 20); do
  if curl -fsS --max-time 10 "https://$HOST/healthz" >/dev/null 2>&1; then
    https_ok=1
    break
  fi
  # Some networks don't let a server reach its own public address; a certificate issued by
  # Let's Encrypt proves the internet can reach it, which is what matters.
  if docker compose logs caddy 2>/dev/null | grep -q 'certificate obtained successfully'; then
    https_ok=1
    break
  fi
  sleep 5
done
if [ "${https_ok:-0}" = 1 ]; then
  say "Done. Jarvis is live at https://$HOST/app"
  echo "    Vapi Custom LLM URL: https://$HOST/phone/vapi"
else
  echo
  echo "Jarvis is running, but https://$HOST is not reachable yet." >&2
  echo "Most likely the Oracle security list does not allow ports 80 and 443 (see docs/DEPLOY_ORACLE.md)." >&2
  echo "Caddy's log:" >&2
  docker compose logs --tail 20 caddy >&2
  exit 2
fi
