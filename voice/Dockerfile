# Service de transcription locale. Le modèle est téléchargé au build uniquement ;
# à l'exécution, HF_HUB_OFFLINE interdit tout accès réseau sortant.
# Contexte de build : le dossier voice/ (docker build voice/).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 WHISPER_DIR=/opt/whisper
ARG WHISPER_MODEL=small
ENV WHISPER_MODEL=${WHISPER_MODEL}
WORKDIR /app
COPY requirements.txt voice/
RUN pip install --no-cache-dir -r voice/requirements.txt
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/opt/whisper')"
ENV HF_HUB_OFFLINE=1
COPY __init__.py app.py voice/
USER 10001:10001
EXPOSE 9000
CMD ["uvicorn", "voice.app:app", "--host", "0.0.0.0", "--port", "9000", "--no-access-log"]
