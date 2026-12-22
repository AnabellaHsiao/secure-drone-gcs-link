#!/usr/bin/env bash
# Creates a certificate authority (CA), then a key and certificate per device
set -euo pipefail
cd "$(dirname "$0")"
umask 077                      # key files readable only by you

[ -e keys ] && { echo "keys/ already exists. Delete it to start over."; exit 1; }
mkdir -p keys/ca

newkey() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1"; }

# 1. The CA: the "ID card office"
newkey keys/ca/ca.key
openssl req -x509 -new -key keys/ca/ca.key -days 365 -subj "/CN=fleet-ca" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -out keys/ca/ca.crt

# 2. An "ID card" for one device: issue <name> <extensions>
issue() {
  dir="keys/$1"
  mkdir -p "$dir"
  newkey "$dir/key.pem"
  openssl req -new -key "$dir/key.pem" -subj "/CN=$1" -out "$dir/req.csr"
  printf "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nauthorityKeyIdentifier=keyid\n$2\n" > "$dir/ext"
  openssl x509 -req -in "$dir/req.csr" -CA keys/ca/ca.crt -CAkey keys/ca/ca.key \
    -set_serial "0x$(openssl rand -hex 16)" -days 90 -extfile "$dir/ext" -out "$dir/cert.pem"
  cp keys/ca/ca.crt "$dir/ca.crt"
  rm "$dir/req.csr" "$dir/ext"
}
# GCS is the TLS server; drones connect to 127.0.0.1, so list it in the certificate
issue gcs "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost"

# Drones are TLS clients: one key each, so losing one doesn't expose the others
issue drone1 "extendedKeyUsage=clientAuth"
issue drone2 "extendedKeyUsage=clientAuth"
issue drone3 "extendedKeyUsage=clientAuth"

echo "Done. Keys are in keys/"