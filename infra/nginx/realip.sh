#!/bin/sh
# Runs from the nginx image's /docker-entrypoint.d before nginx starts.
# When CloudGuard sits behind another reverse proxy or load balancer, list its address(es) in CG_TRUSTED_PROXIES
# (comma separated IPs or CIDRs) so CloudGuard sees the visitor's real IP (rate limits, audit log) from X-Forwarded-For.
out=/etc/nginx/realip.conf
: > "$out"
for p in $(echo "${CG_TRUSTED_PROXIES:-}" | tr ',' ' '); do
  case "$p" in
    *[!0-9a-fA-F.:/]*) echo "cloudguard: ignoring invalid CG_TRUSTED_PROXIES entry '$p'" >&2; continue ;;
  esac
  echo "set_real_ip_from $p;" >> "$out"
done
if [ -s "$out" ]; then
  printf 'real_ip_header X-Forwarded-For;\nreal_ip_recursive on;\n' >> "$out"
  echo "cloudguard: trusting X-Forwarded-For from ${CG_TRUSTED_PROXIES}"
fi
