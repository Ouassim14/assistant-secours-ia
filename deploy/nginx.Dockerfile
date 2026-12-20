FROM nginx:1.30-alpine
RUN apk add --no-cache openssl curl
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --chmod=755 init-local.sh /docker-entrypoint.d/40-init-local.sh
COPY --chmod=755 classer.sh /usr/local/bin/classer
