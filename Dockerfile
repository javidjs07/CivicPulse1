# CivicPulse pipeline image. Contains NO client data and NO secrets: data is mounted at run time.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CIVICPULSE_HOME=/app

WORKDIR /app

# Install dependencies first so Docker can cache this layer.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

# Configuration and SQL are read at run time relative to CIVICPULSE_HOME.
COPY config ./config
COPY sql ./sql

# Run as an unprivileged user. Data directories are created here and meant to be
# replaced by volumes (see docker-compose.yml).
RUN useradd --create-home --uid 1000 civicpulse \
    && mkdir -p data/raw data/staging data/processed reports logs \
    && chown -R civicpulse:civicpulse /app
USER civicpulse

VOLUME ["/app/data", "/app/reports", "/app/logs"]

ENTRYPOINT ["python", "-m", "civicpulse.cli"]
CMD ["run"]
