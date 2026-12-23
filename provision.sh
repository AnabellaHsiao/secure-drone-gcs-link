#!/usr/bin/env bash
# Creates a certificate authority (CA), then a key and certificate per device
set -euo pipefail
cd "$(dirname "$0")"
umask 077                      # key files readable only by you


#new key creation
newkey() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -pkeyopt ec_param_enc:named_curve -out "$1"; }



# 2. An "ID card" for one device: issue <name> <extensions>
issue() {
  dir="keys/$1"
  mkdir -p "$dir"
  newkey "$dir/key.pem"
  openssl req -new -key "$dir/key.pem" -subj "/CN=$1" -out "$dir/req.csr"
  printf "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nauthorityKeyIdentifier=keyid\n$2\n" > "$dir/ext"
  openssl x509 -req -in "$dir/req.csr" -CA keys/ca/ca.crt -CAkey keys/ca/ca.key \
    -set_serial "0x$(openssl rand -hex 16)" -days 90 -sha256 -extfile "$dir/ext" -out "$dir/cert.pem"
  cp keys/ca/ca.crt "$dir/ca.crt"
  rm "$dir/req.csr" "$dir/ext"
}
# Add one GCS. The drones already trust our CA, so their keys don't change.
# Runs before the setup below, so the existing CA is never replaced.
if [ "${1:-}" = "add-gcs" ]; then
  name="${2:-}"
  ip="${3:-}"
  [[ "$name" =~ ^gcs[0-9]+$ && "$ip" =~ ^[0-9.]+$ ]] || { echo "Usage: $0 add-gcs gcs2 <ip>"; exit 1; }
  [ -e keys/ca/ca.key ] || { echo "No CA yet. Run $0 first."; exit 1; }
  [ -e "keys/$name" ] && { echo "keys/$name already exists."; exit 1; }
  issue "$name" "extendedKeyUsage=serverAuth\nsubjectAltName=IP:$ip"
  echo "Done. New GCS keys are in keys/$name"
  exit 0
fi
[ $# -eq 0 ] || { echo "Unknown option: $1"; exit 1; }
[ -e keys ] && { echo "keys/ already exists. Delete it to start over."; exit 1; }
mkdir -p keys/ca
# 1. The CA: the "ID card office"
newkey keys/ca/ca.key
openssl req -x509 -new -sha256 -key keys/ca/ca.key -days 365 -subj "/CN=fleet-ca" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -out keys/ca/ca.crt
# GCS is the TLS server; drones connect to 127.0.0.1, so list it in the certificate
issue gcs "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost"

# Drones are TLS clients: one key each, so losing one doesn't expose the others
issue drone1 "extendedKeyUsage=clientAuth"
issue drone2 "extendedKeyUsage=clientAuth"
issue drone3 "extendedKeyUsage=clientAuth"

echo "Done. Keys are in keys/"