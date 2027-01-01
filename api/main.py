"""Socle FastAPI du lot A. Les routes du parcours appartiennent au lot C."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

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
from api.graph.ingestion import COLLECTION_NAME, ingest_all_protocols
from api.recherche import BASE, EMBED_MODEL, QDRANT_URL, indexer


logger = logging.getLogger("uvicorn.error")
RETRY_SECONDS = 10


async def _initialiser(app: FastAPI) -> None:
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        await ingest_all_protocols(client)
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        await indexer(client)
    await classer(Message(texte="Ceci est un test de démarrage."), delai=240)
    app.state.initialise = True


async def _essayer_initialisation(app: FastAPI) -> None:
    try:
        await _initialiser(app)
    except (httpx.HTTPError, ModeleIndisponible, SortieInvalide) as exc:
        logger.warning(
            "Initialisation Qdrant/Ollama indisponible (%s). Nouvel essai dans %s s.",
            type(exc).__name__, RETRY_SECONDS,
        )


async def _reessayer(app: FastAPI) -> None:
    while not app.state.initialise:
        await asyncio.sleep(RETRY_SECONDS)
        await _essayer_initialisation(app)


@asynccontextmanager
async def demarrage(app: FastAPI):
    app.state.initialise = False
    await _essayer_initialisation(app)
    reprise = None if app.state.initialise else asyncio.create_task(_reessayer(app))
    try:
        yield
    finally:
        if reprise is not None:
            reprise.cancel()
            with suppress(asyncio.CancelledError):
                await reprise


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
    if not getattr(app.state, "initialise", False):
        return erreur(503, "service_indisponible", "Initialisation en cours.")
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            (await client.get(f"{QDRANT_URL}/readyz")).raise_for_status()
            (await client.get(BASE)).raise_for_status()
            (await client.get(f"{QDRANT_URL}/collections/{COLLECTION_NAME}")).raise_for_status()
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
