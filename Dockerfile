FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MATHQUEST_PORT=8488 \
    MATHQUEST_DB=/data/mathquest.db

LABEL org.opencontainers.image.source="https://github.com/kduchrow/MathQuest" \
      org.opencontainers.image.title="MathQuest" \
      org.opencontainers.image.description="Gamified math trainer - 3 daily units, points, streak, federated leaderboard" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app
COPY app ./app
COPY run.py ./

RUN useradd --create-home --uid 1000 mq \
    && mkdir -p /data \
    && chown -R mq:mq /data /app

USER mq
VOLUME ["/data"]
EXPOSE 8488

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8488/api/v1/health', timeout=4).status == 200 else 1)"

CMD ["python3", "run.py"]
