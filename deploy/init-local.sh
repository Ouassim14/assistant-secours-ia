#!/bin/sh
set -eu
umask 077
cd /etc/nginx/local

if [ ! -s cert.pem ] || [ ! -s key.pem ] || ! openssl x509 -checkend 86400 -noout -in cert.pem; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 90 \
        -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
        -keyout key.pem -out cert.pem
fi

if [ ! -s api-key ]; then
    openssl rand -hex 32 > api-key
fi
printf '"%s" 1;\n' "$(cat api-key)" > api-key.map
