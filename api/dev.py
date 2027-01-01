"""Développement local du lot C : routes du parcours + page web, sans Ollama obligatoire.

    python -m uvicorn api.dev:app --reload --port 8000   puis   http://localhost:8000/

Par défaut, le parcours fictif ([TEST]) remplace l'arbre du lot B, pour essayer
l'interface sans Qdrant. PARCOURS=fiches utilise l'arbre et les fiches réelles
(repli prudent tant qu'elles ne sont pas validées). VOICE_URL active la voix.
Ne pas utiliser en production : l'API du lot A (api.main) et nginx restent la référence.
"""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api import parcours
from api.adaptateur import ParcoursFictif

WEB = Path(__file__).resolve().parent.parent / "web"

if os.getenv("PARCOURS", "fictif") != "fiches":
    parcours.PARCOURS = ParcoursFictif()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(parcours.router)
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
