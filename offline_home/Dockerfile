FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --prefer-binary -r /app/requirements.txt

COPY run.sh /app/run.sh
COPY app /app/app

RUN chmod +x /app/run.sh && mkdir -p /data

EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8099/api/health || exit 1

LABEL \
    io.hass.name="Offline Home Control" \
    io.hass.description="Lokale Offline-Steuerung und Netzwerk-Scanner für Smart-Home-Geräte (Shelly Gen1/2/3/4, Fronius & lokale Web-UIs)" \
    io.hass.arch="aarch64|amd64" \
    io.hass.type="addon" \
    io.hass.version="1.8.10" \
    org.opencontainers.image.title="Offline Home Control" \
    org.opencontainers.image.description="Lokale Offline-Steuerung und Netzwerk-Scanner für Smart-Home-Geräte" \
    org.opencontainers.image.source="https://github.com/gmeini0601/ha-offline-home-control" \
    org.opencontainers.image.version="1.8.10" \
    org.opencontainers.image.authors="gmeini0601"

CMD ["/app/run.sh"]
