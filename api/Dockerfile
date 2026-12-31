FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY api/requirements.txt api/
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 120 -r api/requirements.txt
COPY api/ api/
COPY tests/ tests/
COPY data/ data/
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
