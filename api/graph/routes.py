"""Accès aux consignes sans exposer les brouillons ni les métadonnées de relecture."""

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from api.graph.decision import decide
from api.graph.retrieval import (
    DuplicateProtocolStep,
    ProtocolNotValidated,
    ProtocolStepNotFound,
)
from api.graph.schemas import DecisionInput, DecisionResult, TranslationNotReviewed

router = APIRouter()


@router.post("/api/decision", response_model=DecisionResult)
async def decision(demande: DecisionInput) -> DecisionResult:
    try:
        return await decide(demande)
    except TranslationNotReviewed:
        raise HTTPException(403, "traduction_non_relue") from None
    except ProtocolNotValidated:
        raise HTTPException(403, "fiche_non_validee") from None
    except ProtocolStepNotFound:
        raise HTTPException(404, "etape_inconnue") from None
    except (ValidationError, DuplicateProtocolStep, httpx.HTTPError):
        raise HTTPException(503, "protocole_indisponible") from None
    except ValueError:
        raise HTTPException(422, "reponse_invalide") from None
