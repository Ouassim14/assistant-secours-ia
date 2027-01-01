"""Récupération d'une étape par identifiants exacts uniquement."""

import os

import httpx

from api.graph.ingestion import COLLECTION_NAME, QDRANT_URL
from api.graph.schemas import ProtocolApproval, ProtocolId, ProtocolStep


class ProtocolStepNotFound(LookupError):
    """Aucune étape ne correspond aux identifiants demandés."""


class ProtocolNotValidated(PermissionError):
    """L'étape existe, mais sa fiche n'est pas validée."""


class DuplicateProtocolStep(RuntimeError):
    """Plusieurs points correspondent au même identifiant exact."""


async def _get_protocol_step(
    protocol_id: ProtocolId, step_id: str, client: httpx.AsyncClient
) -> ProtocolStep:
    response = await client.post(
        f"{QDRANT_URL}/collections/{COLLECTION_NAME}/points/scroll",
        json={
            "filter": {
                "must": [
                    {"key": "protocol_id", "match": {"value": protocol_id}},
                    {"key": "step_id", "match": {"value": step_id}},
                ]
            },
            "limit": 2,
            "with_payload": True,
            "with_vectors": False,
        },
    )
    response.raise_for_status()
    result = response.json()["result"]["points"]
    if not result:
        raise ProtocolStepNotFound(f"Étape inconnue : {protocol_id}/{step_id}")
    if len(result) != 1:
        raise DuplicateProtocolStep(f"Étape non unique : {protocol_id}/{step_id}")

    payload = result[0]["payload"]
    if payload.get("status") != "valide" or payload.get("validation") is None:
        raise ProtocolNotValidated(f"Fiche non validée : {protocol_id}")
    ProtocolApproval.model_validate(payload["validation"])
    step = ProtocolStep.model_validate(
        {
            "step_id": payload["step_id"],
            "text": payload["text"],
            "translations": payload.get("translations", {}),
            "source": payload["source"],
            "question": payload.get("question"),
            "transitions": payload.get("transitions", {}),
        }
    )
    # La collection privée conserve aussi les brouillons. Ne jamais les exposer au parcours.
    return step.model_copy(update={"translations": {
        language: translation for language, translation in step.translations.items()
        if translation.review.approved
    }})


async def get_protocol_step(
    protocol_id: ProtocolId,
    step_id: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> ProtocolStep:
    """Renvoyer le texte stocké, sans reformulation ni recherche sémantique."""
    if client is not None:
        return await _get_protocol_step(protocol_id, step_id, client)

    async with httpx.AsyncClient(
        base_url=os.getenv("QDRANT_URL", QDRANT_URL).rstrip("/"),
        timeout=10,
        trust_env=False,
    ) as owned_client:
        return await _get_protocol_step(protocol_id, step_id, owned_client)
