#!/usr/bin/env bash
# One-time setup of the CloudGuard platform on a fresh Ubuntu 22.04/24.04 host.
# Usage: sudo scripts/install-server.sh your.domain.com admin@your.domain.com
set -euo pipefail
DOMAIN="${1:?domain required}"; EMAIL="${2:?admin email required}"
cd "$(dirname "$0")/.."
if ! command -v docker >/dev/null; then
  apt-get update && apt-get install -y ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
  apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
if [ ! -f .env ]; then
  cp .env.example .env
  rnd() { openssl rand -hex 32; }
  sed -i "s|^CG_DOMAIN=.*|CG_DOMAIN=$DOMAIN|; s|^CG_PUBLIC_URL=.*|CG_PUBLIC_URL=https://$DOMAIN|; s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(rnd)|; s|^CG_SECRET_KEY=.*|CG_SECRET_KEY=$(rnd)|" .env
  chmod 600 .env
  echo ".env created — review SMTP / billing settings in it."
fi
if [ ! -f infra/nginx/certs/fullchain.pem ]; then
  if command -v certbot >/dev/null || apt-get install -y certbot; then
    HOOK="cp -L /etc/letsencrypt/live/$DOMAIN/fullchain.pem /etc/letsencrypt/live/$DOMAIN/privkey.pem $PWD/infra/nginx/certs/ && docker compose -f $PWD/docker-compose.yml exec -T nginx nginx -s reload || true"
    docker compose stop nginx 2>/dev/null || true
    certbot certonly --standalone -d "$DOMAIN" -m "$EMAIL" --agree-tos -n --deploy-hook "$HOOK" \
      && cp -L "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" "/etc/letsencrypt/live/$DOMAIN/privkey.pem" infra/nginx/certs/ \
      || { echo "certbot failed; using a self-signed certificate"; scripts/gen-selfsigned-cert.sh "$DOMAIN"; }
  fi
fi
docker compose up -d --build
echo "Waiting for API..."; for i in $(seq 1 60); do curl -fsk "https://localhost/api/v1/health" >/dev/null && break; sleep 3; done
echo "Done. Create the first admin with:"
echo "  docker compose exec api python -m cloudguard.cli create-user $EMAIL 'Your Company' --platform-admin"
