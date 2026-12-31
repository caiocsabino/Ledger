# Ledger game server. Build from the repository root:
#     docker compose up --build
# The image has no game: the game folder is mounted at /app/game (docker-compose.yml: LEDGER_GAME_PATH, by default
# ./game_chess). Its workers are built when the server starts (and cached in /data/build), from the game's generated
# code (<game>/generated/<runtime>, made by build_models.sh). LEDGER_RUNTIME picks their language: cpp (the default,
# the image keeps a compiler for it), python, or java (build the image with INSTALL_JAVA=1 for a JDK).
# New logic or data versions: generate them and restart the container.
FROM python:3.12-slim

ARG INSTALL_JAVA=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ \
 && if [ "$INSTALL_JAVA" = "1" ]; then apt-get install -y --no-install-recommends default-jdk-headless; fi \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt

COPY ledger/cpp/include ledger/cpp/include
COPY ledger/cpp/src ledger/cpp/src
COPY ledger/java/src ledger/java/src
COPY ledger/python ledger/python
COPY externals/cpp2json/cpp2json.h externals/cpp2json/cpp2json.h
COPY server server

RUN useradd --create-home --uid 10001 ledger && mkdir /data && chown ledger /data
USER ledger

ENV LEDGER_REPO_ROOT=/app \
    LEDGER_GAME_DIR=/app/game \
    LEDGER_RUNTIME=cpp \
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
