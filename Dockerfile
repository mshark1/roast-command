# Roast Command in a container. See docs/SELF_HOSTING.md.
# Python 3.14 is what the project is developed and tested on.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1

WORKDIR /app

# Runtime packages only: pytest and httpx are for the tests. requirements.txt stays the one list CI pins.
COPY requirements.txt .
RUN grep -viE '^(pytest|httpx)==' requirements.txt > /tmp/runtime.txt \
    && python -m pip install -r /tmp/runtime.txt \
    && rm /tmp/runtime.txt

COPY roastcmd ./roastcmd
COPY web ./web
COPY assets ./assets
COPY LICENSE ./LICENSE

# Cooks live in /data/cooks (the radio log and probe map sit next to it in /data). Mount a volume there.
RUN useradd --system --uid 10001 --home-dir /app roast \
    && mkdir -p /data/cooks && chown -R roast /data
USER roast
VOLUME /data

EXPOSE 8433
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8433/api/state', timeout=4)"]

# Typed readings, no hardware. For a simulated cook add --demo (replacing the default argument below keeps
# the demo out of /data). The server listens on all interfaces inside the container; publish the port on a
# narrower address if you want to (see compose.yaml).
ENTRYPOINT ["python", "-m", "roastcmd.server"]
CMD ["--data", "/data/cooks", "--allow-sleep"]
