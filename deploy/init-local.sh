#!/bin/sh
set -eu
umask 077
cd /etc/nginx/local

san="DNS:localhost,IP:127.0.0.1"
if [ -n "${LAN_IP:-}" ]; then
    case "$LAN_IP" in *[!0-9.]*) exit 1;; esac
    san="$san,IP:$LAN_IP"
fi

if [ ! -s ca.pem ] || [ ! -s ca.key ] || ! openssl x509 -checkend 8035200 -noout -in ca.pem; then
    openssl req -x509 -newkey rsa:3072 -nodes -days 730 \
        -subj "/CN=Assistant Secours - CA de demonstration" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout ca.key -out ca.pem
fi

if [ ! -s key.pem ] || [ ! -s cert.pem ] || [ "$(cat san 2>/dev/null || true)" != "$san" ] || \
    ! openssl verify -CAfile ca.pem cert.pem || ! openssl x509 -checkend 86400 -noout -in cert.pem; then
    openssl req -new -newkey rsa:2048 -nodes -subj "/CN=localhost" -keyout key.pem -out local.csr
    printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$san" > local.ext
    openssl x509 -req -in local.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
        -days 90 -extfile local.ext -out cert.pem
    printf '%s' "$san" > san
fi

if [ ! -s api-key ]; then
    openssl rand -hex 32 > api-key
fi
printf '"%s" 1;\n' "$(cat api-key)" > api-key.map
