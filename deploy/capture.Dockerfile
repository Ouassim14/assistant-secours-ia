FROM nginx:1.30-alpine
RUN apk add --no-cache tcpdump
ENTRYPOINT ["tcpdump"]
