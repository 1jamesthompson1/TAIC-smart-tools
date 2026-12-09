FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# Install the project into `/app`
WORKDIR /app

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

# Then, add the rest of the project source code and install it
# Installing separately from its dependencies allows optimal layer caching
COPY . /app

# fail the build if .env or .git is present, but fail the build
# rather than silently bake credentials or VCS history into the image.
RUN test ! -e /app/.env && test ! -e /app/.git

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# Place executables in the environment at the front of the path
ENV PATH="/app/.venv/bin:$PATH"

# Build documentation site
RUN uv run zensical build

# The SPA is built in the Node stage and served by FastAPI.
COPY --from=frontend /frontend/dist /app/frontend/dist

# Install necessary packages for Azure CLI and runtime dependencies
RUN apt-get update && apt-get install -y \
    curl \
    gnupg \
    apt-transport-https \
    ca-certificates \
    lsb-release \
    && rm -rf /var/lib/apt/lists/*

# Download and install the Microsoft package repository for azcopy
RUN curl -sSL -O https://packages.microsoft.com/config/debian/12/packages-microsoft-prod.deb && \
    dpkg -i packages-microsoft-prod.deb && \
    rm packages-microsoft-prod.deb && \
    apt-get update

# Install azcopy
RUN apt-get install -y azcopy && rm -rf /var/lib/apt/lists/*

# Copy and make startup scripts executable
COPY startup.sh /app/startup.sh
RUN chmod +x /app/startup.sh

# Run the application as a non-root user. The vector DB download at startup
# writes to /app/vectordb, so that directory must be owned by the app user.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/vectordb \
    && chown -R appuser:appuser /app
USER appuser

# Set the port for the application
ENV PORT=8080

# Expose the port that the app runs on
EXPOSE ${PORT}

# Let orchestrators detect a hung process. The start period allows time for the
# vector database download and documentation/startup checks.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

# Reset the entrypoint, don't invoke `uv`
ENTRYPOINT []

# Command to run the startup script (which handles vectordb download and starts the app)
CMD ["/app/startup.sh"]
