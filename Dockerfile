FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MATHQUEST_PORT=8488 \
    MATHQUEST_DB=/data/mathquest.db \
    MATHQUEST_DATA_DIR=/data \
    PUID=1000 \
    PGID=1000

LABEL org.opencontainers.image.source="https://github.com/kduchrow/EulerQuest" \
      org.opencontainers.image.title="EulerQuest" \
      org.opencontainers.image.description="Gamified math trainer - 3 daily units, points, streak, federated leaderboard" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app
# Optional relay transport (app/relay.py imports websockets lazily; stdlib-only otherwise)
RUN pip install --no-cache-dir "websockets>=13,<16"
COPY app ./app
COPY run.py entrypoint.py ./

RUN useradd --create-home --uid 1000 mq \
    && mkdir -p /data \
    && chown -R mq:mq /data /app

# Fixes /data ownership to PUID:PGID (Unraid: 99:100) and then drops privileges.
# Stays root only long enough for the chown, unless PUID=0 is requested explicitly.
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8488/api/v1/health', timeout=4).status == 200 else 1)"

VOLUME ["/data"]
EXPOSE 8488

ENTRYPOINT ["python3", "/app/entrypoint.py"]
