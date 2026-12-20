"""Seule la situation validée peut sortir de ce module."""

import asyncio
import os
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, Json, ValidationError

from api.exemples import contextualiser

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    texte: str = Field(min_length=1, max_length=500)


class Classement(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    situation: Literal["inconscience", "arret_cardiaque", "ambigu", "hors_perimetre"]


class _MessageOllama(BaseModel):
    role: Literal["assistant"]
    content: Json[Classement]


class _ReponseOllama(BaseModel):
    done: Literal[True]
    done_reason: Literal["stop"]
    message: _MessageOllama


class SortieInvalide(Exception):
    """Le modèle a renvoyé une sortie inexploitable."""


class ModeleIndisponible(Exception):
    """Ollama n'a pas pu traiter la demande."""


PROMPT = """Classifie le message en une seule catégorie.
inconscience = ne répond pas, inconscient, ne se réveille pas.
arret_cardiaque = arrêt cardiaque, ne répond pas ET respiration absente ou anormale.
ambigu = urgence vague, doute, pas de détails.
hors_perimetre = autre blessure, autre sujet ou demande de conseil.
JSON uniquement, aucune consigne."""


async def classer(message: Message, *, delai: float = 60) -> Classement:
    """Classer le texte seul. Ne jamais transformer un échec technique en étiquette."""
    requete = {
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": contextualiser(message.texte)},
        ],
        "format": Classement.model_json_schema(),
        "stream": False,
        "options": {"temperature": 0, "seed": 42, "num_predict": 40, "num_ctx": 2048},
    }
    try:
        async with asyncio.timeout(delai), httpx.AsyncClient(timeout=delai, trust_env=False) as client:
            reponse = await client.post(f"{OLLAMA_URL}/api/chat", json=requete)
            reponse.raise_for_status()
    except (httpx.HTTPError, TimeoutError):
        raise ModeleIndisponible from None

    try:
        return _ReponseOllama.model_validate_json(reponse.content).message.content
    except ValidationError:
        # L'erreur Pydantic peut contenir la sortie brute du modèle.
        raise SortieInvalide from None
