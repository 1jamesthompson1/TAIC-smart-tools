#!/usr/bin/env bash

# ----------------------------------------------------------------------
# FOR PRODUCTION DEPLOYMENT ONLY
# ----------------------------------------------------------------------
# For development, use 'uv run working_files/dev.py' to start the app with auto-reload and docs rebuilding.
#
# Container entrypoint. Downloads the LanceDB vector database from Azure
# Blob Storage using the app's managed identity when VECTORDB_PATH is local,
# then starts uvicorn. Set VECTORDB_PATH to a remote URI (for example
# az://vectordb/prod) to skip the download and let LanceDB read it directly.

set -Eeuo pipefail

APP_DIR="${APP_DIR:-/app}"
cd "${APP_DIR}"
APP_ROOT="$(pwd -P)"

AZCOPY_ATTEMPTS="${AZCOPY_ATTEMPTS:-3}"
AZCOPY_RETRY_SECONDS="${AZCOPY_RETRY_SECONDS:-5}"
if ! [[ "${AZCOPY_ATTEMPTS}" =~ ^[1-9][0-9]*$ ]]; then
    AZCOPY_ATTEMPTS=3
fi
if ! [[ "${AZCOPY_RETRY_SECONDS}" =~ ^[0-9]+$ ]]; then
    AZCOPY_RETRY_SECONDS=5
fi

run_with_retries() {
    local description="$1"
    shift
    local attempt=1
    local delay
    while true; do
        if "$@"; then
            return 0
        fi
        if (( attempt >= AZCOPY_ATTEMPTS )); then
            echo "${description} failed after ${AZCOPY_ATTEMPTS} attempt(s)" >&2
            return 1
        fi
        delay=$((attempt * AZCOPY_RETRY_SECONDS))
        echo "${description} failed (attempt ${attempt}/${AZCOPY_ATTEMPTS}); retrying in ${delay}s..." >&2
        sleep "${delay}"
        attempt=$((attempt + 1))
    done
}

VERSION=$(awk -F'"' '/^version = / { print $2; exit }' pyproject.toml)
echo "TAIC Smart Assistant version ${VERSION}"

export VECTORDB_PATH="${VECTORDB_PATH:-vectordb}"

if [[ "${VECTORDB_PATH}" == *://* ]]; then
    echo "Using remote vector database at ${VECTORDB_PATH}; skipping local download."
else
    case "${VECTORDB_PATH}" in
        /*) VECTORDB_DIR_RAW="${VECTORDB_PATH}" ;;
        *) VECTORDB_DIR_RAW="${APP_ROOT}/${VECTORDB_PATH}" ;;
    esac

    # Canonicalise before any existence check, read, or recursive delete so
    # paths containing ``..`` or symlinks cannot escape APP_ROOT.
    VECTORDB_DIR="$(realpath -m -- "${VECTORDB_DIR_RAW}")"
    if [[ -z "${VECTORDB_DIR}" || "${VECTORDB_DIR}" == "/" ]]; then
        echo "Refusing to use unsafe VECTORDB_PATH=${VECTORDB_PATH}" >&2
        exit 1
    fi

    if [[ "${VECTORDB_SKIP_DOWNLOAD:-false}" =~ ^([Tt][Rr][Uu][Ee]|1|[Yy][Ee][Ss])$ ]]; then
        if [[ ! -d "${VECTORDB_DIR}/all_document_types.lance" ]]; then
            echo "Preloaded vector database not found at ${VECTORDB_DIR}" >&2
            exit 1
        fi
        echo "Using preloaded vector database at ${VECTORDB_DIR}; skipping download."
    else
        if [[ "${VECTORDB_DIR}" != "${APP_ROOT}/"* ]]; then
            echo "Refusing to replace vector database outside ${APP_ROOT}: ${VECTORDB_DIR}. Set VECTORDB_SKIP_DOWNLOAD=true for a mounted share." >&2
            exit 1
        fi

        ACCOUNT_NAME="${AZURE_STORAGE_ACCOUNT_NAME:-taicdocumentsearcherdata}"
        # VECTORDB_DOWNLOAD_PATH may include the container name, e.g.
        # "vectordb/archive/2026-07-25_17-50-08_prod". Default to the live prod prefix.
        VECTORDB_SOURCE="${VECTORDB_DOWNLOAD_PATH:-vectordb/prod}"
        VECTORDB_SOURCE="${VECTORDB_SOURCE#/}"
        VECTORDB_SOURCE="${VECTORDB_SOURCE#vectordb/}"
        VECTORDB_SOURCE="${VECTORDB_SOURCE%/}"
        VECTORDB_SOURCE_URL="https://${ACCOUNT_NAME}.blob.core.windows.net/vectordb/${VECTORDB_SOURCE}"

        # A completion marker holding the source URL distinguishes a finished
        # download from a partial one and invalidates stale data if the configured
        # source path changes.
        VECTORDB_MARKER="${VECTORDB_DIR}/.download-complete"
        if [[ -f "${VECTORDB_MARKER}" ]] \
            && [[ "$(cat "${VECTORDB_MARKER}")" == "${VECTORDB_SOURCE_URL}" ]] \
            && [[ -d "${VECTORDB_DIR}/all_document_types.lance" ]]; then
            echo "Vector database already exists at ${VECTORDB_DIR}, skipping download..."
        else
            echo "Vector database not found or incomplete, downloading from ${VECTORDB_SOURCE_URL}..."
            rm -rf "${VECTORDB_DIR}"
            mkdir -p "${VECTORDB_DIR}"

            # Microsoft Entra / managed identity only: no SAS token or account key.
            # Auto-login avoids a separate "azcopy login" process and keeps the
            # token in memory instead of an on-disk credential store.
            export AZCOPY_AUTO_LOGIN_TYPE=MSI
            if [[ -n "${AZURE_CLIENT_ID:-}" ]]; then
                export AZCOPY_MSI_CLIENT_ID="${AZURE_CLIENT_ID}"
            fi

            run_with_retries "azcopy copy" azcopy cp "${VECTORDB_SOURCE_URL}/*" "${VECTORDB_DIR}" --recursive --overwrite=true
            printf '%s' "${VECTORDB_SOURCE_URL}" > "${VECTORDB_MARKER}"
            echo "Vector database download completed!"
        fi
    fi

    # Use the same canonical local path for both the download and the app.
    export VECTORDB_PATH="${VECTORDB_DIR}"
fi

PORT="${PORT:-8080}"
echo "Starting the application on port '${PORT}'..."

# Start the FastAPI application. Only trust forwarded headers from the known
# ingress/proxy; set FORWARDED_ALLOW_IPS when that address is not loopback.
exec uvicorn app:app --host 0.0.0.0 --port "${PORT}" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"

