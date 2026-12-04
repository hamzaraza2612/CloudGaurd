#!/usr/bin/env bash
# Self-signed certificate for a server without a domain (IP address) or for testing.
# Use Let's Encrypt when you have a domain (docs/DEPLOYMENT.md).
# Usage: scripts/gen-selfsigned-cert.sh <domain-or-ip> [days]
set -euo pipefail
NAME="${1:-localhost}"
DAYS="${2:-825}"
DIR="$(cd "$(dirname "$0")/.." && pwd)/infra/nginx/certs"
mkdir -p "$DIR"
if [[ "$NAME" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then SAN="IP:$NAME"; else SAN="DNS:$NAME"; fi
openssl req -x509 -nodes -newkey rsa:2048 -days "$DAYS" -subj "/CN=$NAME" -addext "subjectAltName=$SAN" \
  -keyout "$DIR/privkey.pem" -out "$DIR/fullchain.pem"
chmod 600 "$DIR/privkey.pem"
echo "Wrote $DIR/fullchain.pem and privkey.pem for $NAME ($SAN, $DAYS days)"
