#!/usr/bin/env bash
# Generate a self-signed SSL certificate for local ARIA development.
#
# This is only for local development on https://localhost. Browsers will warn
# about the cert; the Vite dev server proxies /ws and /api with secure:false.
#
# Usage:
#   ./scripts/generate_ssl.sh           # writes to project root: key.pem, cert.pem
#   ./scripts/generate_ssl.sh ./certs   # writes to ./certs/key.pem and ./certs/cert.pem

set -euo pipefail

OUT_DIR="${1:-.}"
mkdir -p "${OUT_DIR}"

KEY="${OUT_DIR%/}/key.pem"
CERT="${OUT_DIR%/}/cert.pem"

if [[ -f "${KEY}" || -f "${CERT}" ]]; then
  echo "Refusing to overwrite existing ${KEY} / ${CERT}." >&2
  echo "Delete them first if you really want to regenerate." >&2
  exit 1
fi

if ! command -v openssl >/dev/null 2>&1; then
  echo "openssl is not installed. Please install it and retry." >&2
  exit 2
fi

openssl req -x509 \
  -newkey rsa:2048 \
  -keyout "${KEY}" \
  -out "${CERT}" \
  -days 365 \
  -nodes \
  -subj '/CN=localhost'

chmod 600 "${KEY}"
echo "Wrote ${KEY} and ${CERT} (valid for 365 days)."
