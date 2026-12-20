FROM python:3.12-slim-bookworm

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ffmpeg \
    nginx-light \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default

# cloudflared for remote access: the drive runs it itself when an admin saves a
# tunnel token in setup (app/tunnel.py). Pinned and checked against Cloudflare's
# published SHA-256 for each architecture.
ARG TARGETARCH
ARG CLOUDFLARED_VERSION=2026.11.2
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) sum=56f13335143ec0e22772963290683a84a04114a35ec64cbc794a4d39ff9bb8cf ;; \
      arm64) sum=04a7b7f08bce85d56b26ffe1fdbfbb21a074495a363d16f0783c40e25b5c5281 ;; \
      *) echo "No cloudflared for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /usr/local/bin/cloudflared \
      "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-${TARGETARCH:-amd64}"; \
    echo "${sum}  /usr/local/bin/cloudflared" | sha256sum -c -; \
    chmod 755 /usr/local/bin/cloudflared

COPY app/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app/ /app/
COPY docker/nginx.conf.template /etc/nginx/ugreen-drive.conf.template
COPY scripts/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Runs as root so seteuid can impersonate NAS users: every file operation
# happens as the signed-in NAS user, so UGOS permissions stay in charge.
ENV PYTHONUNBUFFERED=1 \
    WEB_PORT=8790
EXPOSE 8790

HEALTHCHECK --interval=20s --timeout=6s --retries=3 --start-period=25s \
    CMD curl -fsS --max-time 5 "http://127.0.0.1:${WEB_PORT}/api/health" || exit 1

LABEL org.opencontainers.image.source="https://github.com/neelsatyavolu/ugreen-drive" \
      org.opencontainers.image.description="A fast web file browser for Ugreen NAS (UGOS Pro)" \
      org.opencontainers.image.licenses="MIT"

CMD ["/entrypoint.sh"]
