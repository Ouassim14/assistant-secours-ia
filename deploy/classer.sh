#!/bin/sh
# Le corps JSON vient de l'entrée standard. La clé reste dans le conteneur.
set -eu
curl --silent --show-error --fail-with-body \
    --cacert /etc/nginx/local/cert.pem \
    -H "X-API-Key: $(cat /etc/nginx/local/api-key)" \
    --json @- https://127.0.0.1/classer
printf '\n'
