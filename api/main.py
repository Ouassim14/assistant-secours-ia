"""Socle FastAPI du lot A. Les routes du parcours appartiennent au lot C."""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.classification import (
    OLLAMA_MODEL,
    OLLAMA_URL,
    Classement,
    Message,
    ModeleIndisponible,
    SortieInvalide,
    classer,
)
from api.parcours import router as routeur_parcours
from api.graph.routes import router as routeur_decision
from api.recherche import BASE, EMBED_MODEL, QDRANT_URL, indexer


@asynccontextmanager
async def demarrage(app: FastAPI):
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        await indexer(client)
    # Charger les poids seuls ne prépare pas la première inférence sur GPU.
    # Attendre une vraie sortie conforme avant d'accepter les messages.
    await classer(Message(texte="Ceci est un test de démarrage."), delai=240)
    yield


app = FastAPI(lifespan=demarrage, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(routeur_parcours)
app.include_router(routeur_decision)


def erreur(statut: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"erreur": {"code": code, "message": message}}, status_code=statut)


@app.exception_handler(RequestValidationError)
async def entree_invalide(request: Request, exc: RequestValidationError):
    if request.url.path == "/api/decision":
        return erreur(422, "decision_invalide", "Paramètres de décision invalides.")
    return erreur(422, "message_invalide", "Un texte de 1 à 500 caractères est attendu.")


@app.get("/health")
async def sante():
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            (await client.get(f"{QDRANT_URL}/readyz")).raise_for_status()
            (await client.get(BASE)).raise_for_status()
            for nom in (OLLAMA_MODEL, EMBED_MODEL):
                modele = await client.post(f"{OLLAMA_URL}/api/show", json={"model": nom})
                modele.raise_for_status()
    except httpx.HTTPError:
        return erreur(503, "service_indisponible", "Un service interne est indisponible.")
    return {"status": "ok"}


@app.post("/classer", response_model=Classement)
async def classement_technique(message: Message):
    try:
        return await classer(message)
    except SortieInvalide:
        return erreur(502, "sortie_invalide", "Réponse du modèle rejetée.")
    except ModeleIndisponible:
        return erreur(503, "modele_indisponible", "Classement indisponible.")
