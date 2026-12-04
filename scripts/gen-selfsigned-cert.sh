#!/usr/bin/env bash
# Self-signed certificate for testing only. Use Let's Encrypt in production (docs/DEPLOYMENT.md).
set -euo pipefail
DOMAIN="${1:-localhost}"
DIR="$(cd "$(dirname "$0")/.." && pwd)/infra/nginx/certs"
openssl req -x509 -nodes -newkey rsa:2048 -days 30 -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" \
  -keyout "$DIR/privkey.pem" -out "$DIR/fullchain.pem"
chmod 600 "$DIR/privkey.pem"
echo "Wrote $DIR/fullchain.pem and privkey.pem for $DOMAIN"
