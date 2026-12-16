#!/bin/bash
# Generates self-signed certificate for photo album https server.
# Usage: ./make_certs.sh [host_or_ip]
# After generation uncomment "web_cert_file" and "web_key_file" in
# configs/photoalbum.conf and set "web_port": 443

set -e
cd "$(dirname "$0")"

HOST="${1:-photoalbum.local}"
DAYS=3650

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout photoalbum.key \
    -out photoalbum.crt \
    -days $DAYS \
    -subj "/CN=$HOST" \
    -addext "subjectAltName=DNS:$HOST,IP:127.0.0.1"

chmod 600 photoalbum.key
echo "Created certs/photoalbum.crt and certs/photoalbum.key for host $HOST"
