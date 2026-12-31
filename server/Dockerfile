# Ledger game server. Build from the repository root:
#     docker compose up --build
# The C++ game binaries are compiled when the server starts (and cached in /data/build), so the image
# keeps a compiler. New logic or data versions: add the folders under chess/ and restart the container.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt

COPY cpp/include cpp/include
COPY cpp/src cpp/src
COPY externals/cpp2json/cpp2json.h externals/cpp2json/cpp2json.h
COPY server server
COPY chess chess

RUN useradd --create-home --uid 10001 ledger && mkdir /data && chown ledger /data
USER ledger

ENV LEDGER_REPO_ROOT=/app \
    LEDGER_GAME_DIR=/app/chess \
    LEDGER_BUILD_DIR=/data/build \
    LEDGER_DB=/data/ledger.sqlite3 \
    REDIS_URL=redis://redis:6379/0 \
    CXX=g++ \
    PYTHONUNBUFFERED=1

WORKDIR /app/server
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --start-interval=2s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"
CMD ["python", "-m", "ledger_server"]
