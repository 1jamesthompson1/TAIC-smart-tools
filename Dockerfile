FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# Install the project into `/app`
WORKDIR /app

# Install runtime tools before copying application source so source changes do
# not invalidate this layer. curl is used by the healthcheck; azcopy downloads
# the vector database at startup.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && curl -fsSL -o /tmp/packages-microsoft-prod.deb https://packages.microsoft.com/config/debian/12/packages-microsoft-prod.deb \
    && dpkg -i /tmp/packages-microsoft-prod.deb \
    && rm /tmp/packages-microsoft-prod.deb \
    && apt-get update \
    && apt-get install -y --no-install-recommends azcopy \
    && rm -rf /var/lib/apt/lists/*

# Enable bytecode compilation
ENV UV_COMPILE_BYTECODE=1

# Keep container logs unbuffered and avoid writing .pyc files at runtime.
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# Copy from the cache instead of linking since it's a mounted volume
ENV UV_LINK_MODE=copy

# Install the project's dependencies using the lockfile and settings
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev

# Place executables in the environment at the front of the path
ENV PATH="/app/.venv/bin:$PATH"

# Copy only runtime files. The project has `tool.uv.package = false`, so the
# environment installed above does not need a second `uv sync` after this copy.
COPY app.py mkdocs.yml pyproject.toml README.md startup.sh ./
COPY backend ./backend
COPY docs ./docs
COPY skills ./skills

# Fail the build if credentials or VCS history somehow enter the image.
RUN test ! -e /app/.env && test ! -e /app/.git

# Build documentation site
RUN zensical build

# The SPA is built in the Node stage and served by FastAPI.
COPY --from=frontend /frontend/dist /app/frontend/dist

# Run the application as a non-root user. The vector DB download at startup
# writes to /app/vectordb, so that directory must be owned by the app user.
RUN chmod +x /app/startup.sh \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/vectordb \
    && chown -R appuser:appuser /app
USER appuser

# Set the port for the application
ENV PORT=8080
# Keep the default consistent with startup.sh so the downloaded database path
# matches the path the application opens.
ENV VECTORDB_PATH=vectordb

# Expose the port that the app runs on
EXPOSE ${PORT}

# Let orchestrators detect a hung process. The start period allows time for the
# vector database download and documentation/startup checks.
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

# Reset the entrypoint, don't invoke `uv`
ENTRYPOINT []

# Command to run the startup script (which handles vectordb download and starts the app)
CMD ["/app/startup.sh"]
