# CodeSentinel 0.2.5 — single-operator console image (API + embedded Web UI).
#
# The API is loopback-only by design: api/app.py::run_server refuses any bind host
# other than 127.0.0.1 / localhost / ::1 and api/access.py::allowed() rejects every
# Host header that is not localhost/127.0.0.1/[::1]. This image therefore never
# listens on 0.0.0.0. Run it with host networking on Linux (see compose.yaml) so the
# process binds the host loopback directly. docs/DEPLOYMENT.md explains the trade-offs.
#
# Build (needs network for base images, npm registry, PyPI and the git package):
#   docker build -t codesentinel:0.2.5 .
# Do not pass credentials through --build-arg or bake them into a layer.

ARG PYTHON_IMAGE=docker.io/library/python:3.12-slim-bookworm
ARG NODE_IMAGE=docker.io/library/node:22-bookworm-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0

# ---- uv binary (version that produced uv.lock, revision 5) -------------------
FROM ${UV_IMAGE} AS uv

# ---- 1. Web console: rebuild the Vite bundle from package-lock.json ----------
FROM ${NODE_IMAGE} AS web
WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/index.html frontend/vite.config.ts frontend/tsconfig.json ./
COPY frontend/tailwind.config.js frontend/postcss.config.js ./
COPY frontend/src ./src

# `npm run build` is `tsc -b && vite build`, output goes to ./dist.
RUN npm run build && test -f dist/index.html && test -d dist/assets

# ---- 2. Wheel: scripts/build_wheel.py embeds frontend/dist into the wheel ----
FROM ${PYTHON_IMAGE} AS wheel
COPY --from=uv /uv /uvx /usr/local/bin/

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=0 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build
# build_wheel.py reads pyproject.toml, README.md, LICENSE, src/codesentinel and
# frontend/dist, then runs `uv build --wheel` in a private staging directory and
# asserts that codesentinel/web/* and the frozen Alembic revision are inside.
COPY pyproject.toml README.md LICENSE ./
COPY src/codesentinel ./src/codesentinel
COPY scripts/build_wheel.py ./scripts/build_wheel.py
COPY --from=web /build/frontend/dist ./frontend/dist

RUN python scripts/build_wheel.py --output /dist

# ---- 3. Runtime: locked runtime dependencies + the built wheel, non-root -----
FROM ${PYTHON_IMAGE} AS runtime

# Optional: 1 installs the `dev` extra from uv.lock so the optional ruff/mypy
# adapters are available (bigger image; `doctor` then reports analyzers=ok).
ARG WITH_DEV_EXTRAS=0

ENV PATH="/opt/venv/bin:${PATH}" \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    HOME=/data \
    CODESENTINEL_DATA_DIR=/data \
    CODESENTINEL_PROJECTS_ROOT=/workspace \
    CODESENTINEL_API_HOST=127.0.0.1 \
    CODESENTINEL_API_PORT=8765 \
    CODESENTINEL_LOG_LEVEL=INFO

# git is required (doctor check `git`, Git worktree isolation in repair/worktree.py);
# ca-certificates for outbound HTTPS to model providers when they are configured.
# Nothing here reaches outside the image: no podman, no container runtime socket.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 codesentinel \
 && useradd --system --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin codesentinel \
 && install -d -o 10001 -g 10001 -m 0700 /data \
 && install -d -o 10001 -g 10001 -m 0755 /workspace

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app
# --locked: the dependency set comes from uv.lock and is never re-resolved here.
COPY pyproject.toml uv.lock ./
RUN if [ "${WITH_DEV_EXTRAS}" = "1" ]; then \
        uv sync --locked --no-install-project --extra dev; \
    else \
        uv sync --locked --no-dev --no-install-project; \
    fi \
 && chmod -R a+rX /opt/venv

# Install the wheel (code + embedded codesentinel/web/*) without touching the
# locked dependency set; the package is not editable, so the UI resolves to
# site-packages/codesentinel/web via api/app.py::_default_frontend_dir().
COPY --from=wheel /dist /tmp/wheel-dist
RUN uv pip install --python /opt/venv/bin/python --no-deps /tmp/wheel-dist/codesentinel-*.whl \
 && rm -rf /tmp/wheel-dist /root/.cache

USER 10001:10001

# Loopback health probe: Host header is 127.0.0.1:<port>, which access.allowed() accepts.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c 'import os,sys,urllib.request; p=os.environ.get("CODESENTINEL_API_PORT","8765"); sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:"+p+"/api/v1/health", timeout=3).status == 200 else 1)'

LABEL org.opencontainers.image.title="codesentinel" \
      org.opencontainers.image.description="CodeSentinel single-operator code audit console (loopback only)" \
      org.opencontainers.image.licenses="Apache-2.0"

CMD ["/opt/venv/bin/codesentinel", "serve"]
