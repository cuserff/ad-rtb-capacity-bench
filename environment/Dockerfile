FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    sqlite3 \
    procps \
    && rm -rf /var/lib/apt/lists/*

COPY environment/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock && rm -f /tmp/requirements.lock

RUN useradd -m -u 1000 -s /bin/bash bench

COPY task.toml /app/task.toml
COPY instruction.md /app/instruction.md
COPY workspace /app/workspace

# Security & Anti-Cheat Isolation:
# /tests, /solution, and /milestones are intentionally NOT baked into the agent image.
# The Harbor verifier mounts them read-only (:ro) only during grading/verification.
RUN mkdir -p /logs/verifier /app/data \
    && chown -R bench:bench /app/workspace /app/data /logs/verifier \
    && chmod a-w /app/task.toml /app/instruction.md

USER bench

CMD ["bash"]
