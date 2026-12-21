FROM python:3.12-slim
WORKDIR /app
COPY app ./app
COPY run.py ./
ENV PYTHONUNBUFFERED=1 \
    MATHQUEST_PORT=8488 \
    MATHQUEST_DB=/data/mathquest.db
VOLUME ["/data"]
EXPOSE 8488
CMD ["python3", "run.py"]
