FROM ghcr.io/astral-sh/uv:0.8.22-python3.11-bookworm

WORKDIR /workspace

RUN apt-get update \
    && apt-get install --no-install-recommends --yes ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --exclude=.venv --exclude=.git . .

ENV UV_PROJECT_ENVIRONMENT=/opt/opendj-venv

RUN uv sync --frozen --python 3.11 --extra dev

ENV PATH="/opt/opendj-venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    MDT_LIBRARY_MODE=local \
    CLOUDSYNC_DOCKER_E2E=1

CMD ["uv", "run", "--no-sync", "python", "-m", "pytest", "tests/cloudsync/e2e/test_first_sync.py", "tests/cloudsync/e2e/test_same_song_import.py", "--tier-min-selected=5", "--tier-require-executed=slow", "-q"]
