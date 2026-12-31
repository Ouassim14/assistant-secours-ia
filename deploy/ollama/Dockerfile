# Ollama 0.40.22
FROM ollama/ollama@sha256:d7edb5650ebf7affccf385e66c64dd65c73bb4d49b8d56f9d1250f5873ffcc06

ARG MODEL=qwen2.5:7b
ENV OLLAMA_MODELS=/opt/models \
    OLLAMA_NO_CLOUD=1

# Le téléchargement est réservé au build. Ne pas embarquer la clé générée par Ollama.
RUN set -eu; \
    export OLLAMA_HOST=127.0.0.1:11434 HOME=/tmp/ollama-build; \
    ollama serve & pid=$!; \
    trap 'kill "$pid" || true' EXIT; \
    until ollama list >/dev/null 2>&1; do kill -0 "$pid"; sleep 1; done; \
    ollama pull "$MODEL" > /tmp/pull.log 2>&1 || { tail -c 1200 /tmp/pull.log; exit 1; }; \
    ollama pull bge-m3 > /tmp/pull.log 2>&1 || { tail -c 1200 /tmp/pull.log; exit 1; }; \
    ollama show bge-m3; \
    ollama show "$MODEL"; \
    rm -rf /tmp/ollama-build /tmp/pull.log
