# Base images are pinned to an immutable digest (in addition to a human-readable
# tag) so every build resolves the exact same layers — reproducible builds and
# safe rollbacks (#563).

# Stage 1: Build frontend SPA
FROM node:22.23.0-slim@sha256:d9f850096136edbc402debdd8729579a288aac64574ada0ff4db26b6ae58b0b2 AS frontend
# Public Supabase anon key for the savings leaderboard; empty by default so
# the image's leaderboard stays disabled (#589). Pass --build-arg to enable.
ARG OPENJARVIS_LEADERBOARD_PUBLIC_ANON=

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm install --global "$(node -p 'require("./package.json").packageManager')" && \
    npm ci --ignore-scripts
COPY frontend/ .
RUN VITE_SUPABASE_ANON_KEY="${OPENJARVIS_LEADERBOARD_PUBLIC_ANON}" npm run build

# Stage 2: Build Python package
FROM python:3.12.16-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS builder

RUN apt-get update && \
    apt-get install -y --no-install-recommends build-essential ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*

ENV PATH="/root/.cargo/bin:${PATH}"

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | \
        sh -s -- -y --profile minimal --default-toolchain none && \
    rustup toolchain install 1.89 --profile minimal && \
    rustup default 1.89

WORKDIR /app

# Install dependencies from the committed lockfile (#567). `uv export --frozen`
# reads uv.lock as-is (no re-resolution) and emits a fully pinned, hash-verified
# requirements set; `--no-deps` then installs exactly that set. This is a
# separate layer from the source copy so dependency installs stay cached when
# only application code changes.
COPY pyproject.toml uv.lock README.md ./
RUN pip install --no-cache-dir uv && \
    uv export --frozen --no-dev --extra server --extra inference-litellm --no-emit-project > requirements.txt && \
    uv pip install --system --no-deps -r requirements.txt && \
    uv pip install --system --no-deps "maturin>=1.12.6,<2"
# Copy the source and the non-src force-include paths (see pyproject
# [tool.hatch.build.targets.wheel.force-include]) before building the project.
COPY src/ src/
COPY rust/ rust/
COPY scripts/install scripts/install
COPY deploy/windows deploy/windows
COPY configs/openjarvis/examples configs/openjarvis/examples

# Copy built frontend into the server static directory
COPY --from=frontend /src/openjarvis/server/static src/openjarvis/server/static/

# Install the project itself without re-resolving dependencies.
RUN uv pip install --system --no-deps . && \
    maturin build --release \
        --manifest-path rust/crates/openjarvis-python/Cargo.toml \
        --interpreter python3 \
        --out /tmp/openjarvis-rust-wheel && \
    uv pip install --system --no-deps /tmp/openjarvis-rust-wheel/*.whl && \
    python3 -c "import openjarvis_rust; print('openjarvis_rust ok')" && \
    python3 -m pip uninstall -y maturin && \
    rm -rf /tmp/openjarvis-rust-wheel rust

# Stage 3: Runtime
FROM python:3.12.16-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df

# Runtime system dependencies — the builder stage installed build-essential,
# ca-certificates and curl for compilation, but those libs live outside
# /usr/local (e.g. /usr/lib/x86_64-linux-gnu/libstdc++.so.6) and were not
# copied. The Rust extension and outbound TLS require ca-certificates and
# libstdc++ at runtime (mirrors deploy/docker/Dockerfile.gpu and
# Dockerfile.sandbox which already install them).
RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates libstdc++6 && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local /usr/local
COPY --from=builder /app /app
WORKDIR /app

# Ensure logs are not buffered — Render's log collector needs line-flushed
# output to show startup progress before the health check timeout.
# Disable the PyPI update check in the container — it does a blocking
# urlopen (3s) on every `jarvis serve` start and can push cold start past
# Render's 15s health-check grace.
ENV PYTHONUNBUFFERED=1
ENV OPENJARVIS_NO_UPDATE_CHECK=1

# Fail the build early if the runtime is missing critical dependencies,
# the Rust extension, or the bundled frontend — cheaper than debugging
# a silent startup failure on Render.
RUN python3 -c "import fastapi, uvicorn, litellm; print('server deps ok')" && \
    python3 -c "import openjarvis_rust; print('openjarvis_rust ok')" && \
    python3 -c "from importlib.resources import files; assert files('openjarvis.server').joinpath('static/index.html').is_file(), 'frontend static missing'; print('static ok')" && \
    python3 -c "from openjarvis.cli._presets import available_presets; assert available_presets(), 'presets missing'; print('presets ok')"

# Run as an unprivileged user — the server needs no root privileges, so dropping
# them limits the blast radius of a compromise (#565). The app writes only to
# $HOME (config/cache/state), which is owned by this user.
# Use regular (non-system) group/user with the required UID/GID 10001 so the
# warning "uid 10001 > SYS_UID_MAX 999" does not appear and the account has a
# usable shell for the ENTRYPOINT.
RUN groupadd --gid 10001 openjarvis && \
    useradd --uid 10001 --gid openjarvis \
        --create-home --home-dir /home/openjarvis --shell /bin/bash openjarvis && \
    mkdir -p /home/openjarvis/.openjarvis && \
    chown -R openjarvis:openjarvis /home/openjarvis && \
    chmod 755 /home/openjarvis && \
    chmod -R a+rX /app && \
    chown -R openjarvis:openjarvis /usr/local/lib/python3.12/site-packages/openjarvis* 2>/dev/null || true
ENV HOME=/home/openjarvis
ENV OPENJARVIS_HOME=/home/openjarvis/.openjarvis
USER openjarvis

# Final smoke test as the non-root user — ensures the Rust extension,
# server deps and the console script are usable after the permission fix.
RUN python3 -c "import openjarvis_rust; print('openjarvis_rust non-root ok')" && \
    python3 -c "import fastapi, uvicorn, litellm; print('deps non-root ok')" && \
    jarvis --help >/dev/null && echo "jarvis cli ok" && \
    jarvis serve --help >/dev/null && echo "jarvis serve ok"

EXPOSE 8000
EXPOSE 10000

# Keep `jarvis` as the image entrypoint so Docker and Compose command overrides
# remain subcommands (for example, `docker run IMAGE serve ...`). Platforms
# such as Render replace CMD while preserving this entrypoint.
# The default CMD omits --port so the server can respect $PORT (Render) or
# config.server.port (local) — hardcoding 8000 here would break dynamic port
# assignment.
ENTRYPOINT ["jarvis"]
CMD ["serve", "--host", "0.0.0.0"]
