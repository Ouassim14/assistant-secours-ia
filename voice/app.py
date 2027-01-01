"""Service local de transcription (S2-C4) : faster-whisper, sans aucun appel externe.

POST /transcrire?langue=fr|ar   corps : audio brut (webm/ogg/mp4/wav)   ->  {"texte": "..."}
L'audio est traité en mémoire puis oublié ; rien n'est journalisé ni écrit sur disque.
"""

import io
import os
from functools import lru_cache

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

MODELE = os.getenv("WHISPER_MODEL", "small")
DOSSIER_MODELES = os.getenv("WHISPER_DIR", "/opt/whisper")
TAILLE_MAX = 2 * 1024 * 1024
LANGUES = {"fr", "ar"}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@lru_cache(maxsize=1)
def modele():
    import onnxruntime  # filtre VAD de faster-whisper ; le réseau interne bloque déjà toute sortie
    from faster_whisper import WhisperModel  # import tardif : les tests n'en ont pas besoin

    onnxruntime.disable_telemetry_events()
    return WhisperModel(MODELE, device="cpu", compute_type="int8",
                        download_root=DOSSIER_MODELES, local_files_only=True)


def _transcrire(audio: bytes, langue: str) -> str:
    segments, _ = modele().transcribe(io.BytesIO(audio), language=langue, beam_size=1,
                                      vad_filter=True, condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segments).strip()[:500]


def _erreur(statut: int, code: str) -> JSONResponse:
    return JSONResponse({"erreur": {"code": code, "message": "Transcription impossible."}}, status_code=statut)


@app.get("/health")
async def sante():
    await run_in_threadpool(modele)
    return {"status": "ok"}


@app.post("/transcrire")
async def transcrire(request: Request, langue: str = "fr"):
    audio = await request.body()
    if not audio or len(audio) > TAILLE_MAX:
        return _erreur(413 if audio else 422, "audio_invalide")
    try:
        texte = await run_in_threadpool(_transcrire, audio, langue if langue in LANGUES else "fr")
    except Exception:  # audio illisible, modèle absent : sans détail ni contenu
        return _erreur(422, "audio_invalide")
    return {"texte": texte}
