"""Chargement des fiches dans Qdrant, sans génération ni transformation du texte."""

import os
from uuid import NAMESPACE_URL, uuid5

import httpx

from api.graph.schemas import ProtocolDocument

QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
COLLECTION_NAME = "protocoles"

# La collection Qdrant exige un vecteur. Le parcours n'effectue aucune recherche
# vectorielle : les points sont retrouvés par filtre exact sur leur payload.
UNUSED_VECTOR = [0.0]


async def _ensure_collection(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{QDRANT_URL}/collections/{COLLECTION_NAME}")
    if response.status_code == 404:
        response = await client.put(
            f"{QDRANT_URL}/collections/{COLLECTION_NAME}",
            json={"vectors": {"size": 1, "distance": "Dot"}},
        )
    response.raise_for_status()


def _point_id(protocol_id: str, step_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"assistant-secours-ia:{protocol_id}:{step_id}"))


async def _ingest_protocol(
    protocol: ProtocolDocument, client: httpx.AsyncClient
) -> None:
    await _ensure_collection(client)
    deleted = await client.post(
        f"{QDRANT_URL}/collections/{COLLECTION_NAME}/points/delete?wait=true",
        json={
            "filter": {
                "must": [
                    {
                        "key": "protocol_id",
                        "match": {"value": protocol.protocol_id},
                    }
                ]
            }
        },
    )
    deleted.raise_for_status()
    points = [
        {
            "id": _point_id(protocol.protocol_id, step.step_id),
            "vector": UNUSED_VECTOR,
            "payload": {
                "protocol_id": protocol.protocol_id,
                "version": protocol.version,
                "status": protocol.status,
                "validation": (
                    protocol.validation.model_dump(mode="json")
                    if protocol.validation is not None
                    else None
                ),
                "step_id": step.step_id,
                "text": step.text,
                "translations": {
                    language: translation.model_dump(mode="json")
                    for language, translation in step.translations.items()
                    if translation.review.approved
                },
                "source": step.source.model_dump(mode="json"),
                "question": step.question,
                "transitions": {
                    response: transition.model_dump(mode="json")
                    for response, transition in step.transitions.items()
                },
            },
        }
        for step in protocol.steps
    ]
    response = await client.put(
        f"{QDRANT_URL}/collections/{COLLECTION_NAME}/points?wait=true",
        json={"points": points},
    )
    response.raise_for_status()


async def ingest_protocol(
    protocol: ProtocolDocument, *, client: httpx.AsyncClient | None = None
) -> None:
    """Insérer ou remplacer les étapes d'une fiche dans Qdrant."""
    if client is not None:
        await _ingest_protocol(protocol, client)
        return

    async with httpx.AsyncClient(timeout=10, trust_env=False) as owned_client:
        await _ingest_protocol(protocol, owned_client)
