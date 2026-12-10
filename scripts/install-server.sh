#!/usr/bin/env bash
# One-time setup of the CloudGuard platform on a fresh Ubuntu 22.04/24.04 or Debian 12 host.
# Usage: sudo scripts/install-server.sh monitor.example.com admin@example.com
# Own certificate: put it in infra/nginx/certs/fullchain.pem (certificate + chain) and privkey.pem before running;
# Let's Encrypt is then skipped.
set -euo pipefail
DOMAIN="${1:?domain required}"; EMAIL="${2:?admin email required}"
LABEL='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
if ! [[ "$DOMAIN" =~ ^($LABEL\.)+[A-Za-z]{2,63}$ || "$DOMAIN" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  echo "Not a valid domain name: '$DOMAIN' (example: monitor.example.com, no @ or https://)" >&2; exit 2
fi
[[ "$EMAIL" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || { echo "Not a valid email: '$EMAIL'" >&2; exit 2; }
cd "$(dirname "$0")/.."
. /etc/os-release
DISTRO="$ID"; [ "$DISTRO" = ubuntu ] || [ "$DISTRO" = debian ] || DISTRO=ubuntu
docker_repo() {
  apt-get update && apt-get install -y ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$DISTRO/gpg" -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$DISTRO $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
  apt-get update
}
if ! command -v docker >/dev/null; then
  docker_repo
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
if ! docker buildx version >/dev/null 2>&1; then
  echo "Docker buildx is missing (needed to build the images); installing it from Docker's repository."
  [ -f /etc/apt/sources.list.d/docker.list ] || docker_repo
  apt-get install -y docker-buildx-plugin || {
    echo "Could not install docker-buildx-plugin. Your Docker is probably the distribution's docker.io package." >&2
    echo "Install Docker CE instead: https://docs.docker.com/engine/install/$DISTRO/" >&2; exit 1; }
fi
docker compose version >/dev/null 2>&1 || apt-get install -y docker-compose-plugin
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
HTTPS_PORT=$(grep -E '^CG_HTTPS_PORT=' .env | cut -d= -f2); HTTPS_PORT=${HTTPS_PORT:-443}
EDITION=$(grep -E '^CG_EDITION=' .env | cut -d= -f2); EDITION=${EDITION:-company}
echo "Waiting for API..."; for i in $(seq 1 60); do curl -fsk "https://localhost:$HTTPS_PORT/api/v1/health" >/dev/null && break; sleep 3; done
echo "Done. Create the owner account now (run it from $PWD):"
if [ "$EDITION" = company ]; then
  echo "  cd $PWD && docker compose exec api python -m cloudguard.cli create-user $EMAIL 'Your Company'"
else
  echo "  cd $PWD && docker compose exec api python -m cloudguard.cli create-user $EMAIL 'Your Company' --platform-admin"
fi
