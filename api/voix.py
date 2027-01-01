"""Client du service local de transcription (dossier voice/, S2-C4).

L'audio ne quitte jamais l'infrastructure : il est transmis au seul service VOICE_URL
du réseau interne, puis oublié. Sans VOICE_URL, la voix est simplement indisponible.
"""

import os

import httpx
from pydantic import BaseModel, Field, ValidationError

TAILLE_MAX_AUDIO = 2 * 1024 * 1024  # ~ 60 s d'Opus ; la page coupe à 15 s
DELAI_TRANSCRIPTION = 30
LANGUES_WHISPER = {"fr": "fr", "ar": "ar", "ary": "ar"}  # Whisper n'a pas de code darija


class AudioIllisible(Exception):
    """Le service voice a refusé l'enregistrement (vide, illisible) : le témoin peut réessayer."""


class VoixIndisponible(Exception):
    """Service absent, en panne ou réponse inexploitable."""


class _Transcription(BaseModel):
    texte: str = Field(max_length=2000)


def url_service() -> str | None:
    return os.getenv("VOICE_URL") or None


async def transcrire(audio: bytes, type_audio: str, langue: str) -> str:
    url = url_service()
    if not url:
        raise VoixIndisponible("VOICE_URL non configurée")
    try:
        async with httpx.AsyncClient(timeout=DELAI_TRANSCRIPTION, trust_env=False) as client:
            reponse = await client.post(
                f"{url.rstrip('/')}/transcrire",
                params={"langue": LANGUES_WHISPER.get(langue, "fr")},
                content=audio,
                headers={"Content-Type": type_audio},
            )
            if reponse.status_code == 422:
                raise AudioIllisible
            reponse.raise_for_status()
        return _Transcription.model_validate_json(reponse.content).texte.strip()[:500]
    except (httpx.HTTPError, ValidationError):
        raise VoixIndisponible from None
