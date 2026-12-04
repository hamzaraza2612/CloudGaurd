#!/usr/bin/env bash
# CloudGuard agent installer.  Usage:
#   curl -fsSL https://YOUR-CLOUDGUARD/api/v1/agent/install.sh | sudo bash -s -- --url https://YOUR-CLOUDGUARD --token cge_...
# Options: --no-docker  --no-logs  --ca-file /path/ca.pem   |   --uninstall
set -euo pipefail

URL="" TOKEN="" CA="" NODOCKER=0 NOLOGS=0 UNINSTALL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="$2"; shift 2;;
    --token) TOKEN="$2"; shift 2;;
    --ca-file) CA="$2"; shift 2;;
    --no-docker) NODOCKER=1; shift;;
    --no-logs) NOLOGS=1; shift;;
    --uninstall) UNINSTALL=1; shift;;
    *) echo "Unknown option: $1" >&2; exit 2;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
SVC=cloudguard-agent

if [ "$UNINSTALL" -eq 1 ]; then
  systemctl disable --now "$SVC" 2>/dev/null || true
  rm -f /etc/systemd/system/$SVC.service
  systemctl daemon-reload || true
  rm -rf /opt/cloudguard-agent /var/lib/cloudguard-agent /etc/cloudguard
  id "$SVC" >/dev/null 2>&1 && userdel "$SVC" || true
  echo "CloudGuard agent removed."
  exit 0
fi

[ -n "$URL" ] && [ -n "$TOKEN" ] || { echo "--url and --token are required" >&2; exit 2; }
case "$URL" in https://*) ;; http://localhost*|http://127.0.0.1*) echo "WARNING: plain HTTP, testing only";; *) echo "URL must use https://" >&2; exit 2;; esac
command -v python3 >/dev/null || { echo "python3 is required (apt install python3 / dnf install python3)" >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { echo "python3 >= 3.8 required" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd is required" >&2; exit 1; }

id "$SVC" >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SVC"
if [ "$NODOCKER" -eq 0 ] && getent group docker >/dev/null; then
  # Docker socket access is root-equivalent; it is used read-only by the agent (inventory + logs). See docs/SECURITY.md.
  usermod -aG docker "$SVC"
fi

install -d -m 0755 /opt/cloudguard-agent
install -d -m 0700 -o "$SVC" -g "$SVC" /var/lib/cloudguard-agent
install -d -m 0750 -o root -g "$SVC" /etc/cloudguard
CURL_CA=()
[ -n "$CA" ] && CURL_CA=(--cacert "$CA")
curl -fsSL "${CURL_CA[@]}" "$URL/api/v1/agent/cloudguard-agent.py" -o /opt/cloudguard-agent/cloudguard_agent.py
chmod 0755 /opt/cloudguard-agent/cloudguard_agent.py
curl -fsSL "${CURL_CA[@]}" "$URL/api/v1/agent/cloudguard-agent.service" -o /etc/systemd/system/$SVC.service

ARGS=(enroll --url "$URL" --token "$TOKEN")
if [ -n "$CA" ]; then
  # keep a copy the sandboxed service can always read (ProtectHome hides /root and /home)
  install -m 0644 "$CA" /etc/cloudguard/ca.pem
  ARGS+=(--ca-file /etc/cloudguard/ca.pem)
fi
[ "$NODOCKER" -eq 1 ] && ARGS+=(--no-docker)
[ "$NOLOGS" -eq 1 ] && ARGS+=(--no-logs)
if [ -f /etc/cloudguard/agent.json ]; then
  echo "Existing enrollment found at /etc/cloudguard/agent.json; keeping it (run with --uninstall first to re-enroll)."
else
  CLOUDGUARD_CONFIG=/etc/cloudguard/agent.json CLOUDGUARD_STATE_DIR=/var/lib/cloudguard-agent python3 /opt/cloudguard-agent/cloudguard_agent.py "${ARGS[@]}"
fi
chown root:"$SVC" /etc/cloudguard/agent.json
chmod 0640 /etc/cloudguard/agent.json

systemctl daemon-reload
systemctl enable --now "$SVC"
sleep 2
systemctl --no-pager --lines=5 status "$SVC" || true
echo "CloudGuard agent installed. Logs: journalctl -u $SVC -f"
