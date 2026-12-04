# Build context: repository root (needs apps/agent for the agent download endpoint)
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --system --uid 10001 --home /app cloudguard
WORKDIR /app
COPY apps/api/requirements.txt .
# Optional corporate/proxy CA: docker build --secret id=extra_ca,src=/path/ca.pem
RUN --mount=type=secret,id=extra_ca,required=false sh -c 'if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; pip install -r requirements.txt'
COPY apps/api/cloudguard ./cloudguard
COPY apps/api/migrations ./migrations
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/agent/cloudguard_agent.py apps/agent/install.sh apps/agent/cloudguard-agent.service ./agent_dist/
COPY apps/agent/windows ./agent_dist/windows
COPY apps/agent/kubernetes ./agent_dist/kubernetes
ENV CG_AGENT_DIST_DIR=/app/agent_dist
RUN mkdir -p /var/lib/cloudguard/logs && chown -R cloudguard /var/lib/cloudguard
USER cloudguard
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health',timeout=2)"
CMD ["uvicorn", "cloudguard.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*", "--workers", "2"]
