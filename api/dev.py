"""Développement local du lot C : routes du parcours + page web, sans Ollama obligatoire.

    python -m uvicorn api.dev:app --reload --port 8000   puis   http://localhost:8000/

Ne pas utiliser en production : l'API du lot A (api.main) et nginx restent la référence.
Sans Ollama, le classement échoue vite et le parcours se replie sur « inconscience ».
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api.parcours import router as routeur_parcours

WEB = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(routeur_parcours)
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
