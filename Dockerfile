FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --system --uid 10001 jobhunt \
    && mkdir /data && chown jobhunt /data

USER jobhunt
WORKDIR /data
ENV OUTBOX_DIR=/data/outbox

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health')"]

CMD ["sh", "-c", "jobhunt init-db && jobhunt seed && exec jobhunt serve"]
