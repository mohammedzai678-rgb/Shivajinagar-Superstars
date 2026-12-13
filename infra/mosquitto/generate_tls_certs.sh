#!/usr/bin/env bash
# Generate local Habitat Root CA and Mosquitto MQTTS (port 8883) server certificate.
# Usage: ./infra/mosquitto/generate_tls_certs.sh [BASE_SERVER_IP]
set -euo pipefail

SERVER_IP="${1:-192.168.50.10}"
CERT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/config/certs"
mkdir -p "${CERT_DIR}"

openssl req -x509 -nodes -newkey rsa:4096 -sha256 -days 3650 \
  -subj "/CN=HW2-Habitat-Root-CA/O=HW2-Aerospace-Prototype" \
  -keyout "${CERT_DIR}/ca.key" -out "${CERT_DIR}/ca.crt"

openssl req -nodes -newkey rsa:2048 \
  -subj "/CN=${SERVER_IP}/O=HW2-Mission-Control" \
  -keyout "${CERT_DIR}/server.key" -out "${CERT_DIR}/server.csr"

cat > "${CERT_DIR}/san.ext" <<EOF
subjectAltName = IP:${SERVER_IP},IP:127.0.0.1,DNS:localhost,DNS:mosquitto
extendedKeyUsage = serverAuth
EOF

openssl x509 -req -in "${CERT_DIR}/server.csr" \
  -CA "${CERT_DIR}/ca.crt" -CAkey "${CERT_DIR}/ca.key" -CAcreateserial \
  -out "${CERT_DIR}/server.crt" -days 825 -sha256 -extfile "${CERT_DIR}/san.ext"

chmod 600 "${CERT_DIR}/ca.key" "${CERT_DIR}/server.key"
echo "Generated Habitat CA and Mosquitto TLS certificates in ${CERT_DIR}"
