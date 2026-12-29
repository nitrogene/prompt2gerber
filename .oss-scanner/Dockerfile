# OSS Scanner build: https://github.com/anthropics/oss-scanner
# The scanner builds this image with the repository root as context and audits /src
# with network access disabled, so all Python dependencies are synced from uv.lock here.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

# Scanner contract: repository checkout lives at /src
COPY . /src
WORKDIR /src

RUN uv sync --locked --dev

# Network access is disabled after the build step; configure uv and PATH for offline use.
ENV UV_FROZEN=1 \
    UV_NO_SYNC=1 \
    UV_OFFLINE=1 \
    VIRTUAL_ENV=/src/.venv \
    PATH=/src/.venv/bin:$PATH

# Pre-cache the SHA-256-verified FastRoute runtime while network is still enabled.
RUN prompt2gerber doctor --setup || true

# Smoke-test the environment; a failing test must not abort the image build.
RUN pytest -q -p no:cacheprovider || echo "WARNING: pytest reported failures"
