#!/bin/bash

# ----------------------------------------------------------------------
# FOR PRODUCTION DEPLOYMENT ONLY
# ----------------------------------------------------------------------
# For development, use 'uv run working_files/dev.py' to start the app with auto-reload and docs rebuilding.

# This script downloads the vectordb using azcopy and then starts the application



set -e  # Exit on any error

AZCOPY_ATTEMPTS="${AZCOPY_ATTEMPTS:-3}"
AZCOPY_RETRY_SECONDS="${AZCOPY_RETRY_SECONDS:-5}"

run_with_retries() {
    local description="$1"
    shift
    local attempt=1
    while true; do
        if "$@"; then
            return 0
        fi
        if [ "${attempt}" -ge "${AZCOPY_ATTEMPTS}" ]; then
            echo "${description} failed after ${AZCOPY_ATTEMPTS} attempt(s)"
            return 1
        fi
        local delay=$((attempt * AZCOPY_RETRY_SECONDS))
        echo "${description} failed (attempt ${attempt}/${AZCOPY_ATTEMPTS}); retrying in ${delay}s..."
        sleep "${delay}"
        attempt=$((attempt + 1))
    done
}

VERSION=$(grep -m1 '^version = ' pyproject.toml | sed 's/version = "\(.*\)"/\1/')
echo "TAIC Smart Assistant version ${VERSION}"

# A completion marker distinguishes a finished download from a partial one.
VECTORDB_DIR="/app/vectordb"
VECTORDB_MARKER="${VECTORDB_DIR}/.download-complete"
if [ -f "${VECTORDB_MARKER}" ] && [ -d "${VECTORDB_DIR}/all_document_types.lance" ]; then
    echo "Vector database already exists, skipping download..."
else
    echo "Vector database not found or incomplete, downloading..."

    # Microsoft Entra / managed identity only: no SAS token or account key.
    # AZURE_CLIENT_ID selects a user-assigned identity (for example the
    # dev/beta test identity). Without it, azcopy uses the system-assigned one.
    echo "Downloading vector database using managed identity..."
    if [ -n "${AZURE_CLIENT_ID:-}" ]; then
        run_with_retries "azcopy login" azcopy login --identity --identity-client-id "${AZURE_CLIENT_ID}"
    else
        run_with_retries "azcopy login" azcopy login --identity
    fi
    ACCOUNT_NAME="${AZURE_STORAGE_ACCOUNT_NAME:-taicdocumentsearcherdata}"
    # VECTORDB_DOWNLOAD_PATH may include the container name, e.g.
    # "vectordb/archive/2026-07-25_17-50-08_prod". Default to the live prod prefix.
    VECTORDB_SOURCE="${VECTORDB_DOWNLOAD_PATH:-vectordb/prod}"
    VECTORDB_SOURCE="${VECTORDB_SOURCE#/}"
    VECTORDB_SOURCE="${VECTORDB_SOURCE#vectordb/}"
    run_with_retries "azcopy copy" azcopy cp "https://${ACCOUNT_NAME}.blob.core.windows.net/vectordb/${VECTORDB_SOURCE}/*" "${VECTORDB_DIR}" --recursive --overwrite=true

    touch "${VECTORDB_MARKER}"
    echo "Vector database download completed!"
fi

echo "Starting the application on port '${PORT}'..."


# Start the FastAPI application. Only trust forwarded headers from the known
# ingress/proxy; set FORWARDED_ALLOW_IPS when that address is not loopback.
exec uvicorn app:app --host 0.0.0.0 --port "${PORT}" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"