"""Recherche multilingue dans une collection indépendante des fiches du lot B."""

import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter

import httpx

from api.exemples import EXEMPLES, LANGUES

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434").rstrip("/")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
EMBED_MODEL = "bge-m3"
DIMENSION = 1024
CORPUS = [
    {"texte": texte, "langue": langue, "situation": situation}
    for situation, lignes in EXEMPLES.items()
    for ligne in lignes
    for langue, texte in zip(LANGUES, ligne, strict=True)
]
# Une révision d'exemples ne doit pas réutiliser un ancien vocabulaire sparse.
REVISION = hashlib.sha256(json.dumps(CORPUS).encode()).hexdigest()[:12]
COLLECTION = f"exemples_s2_v1_{REVISION}"
BASE = f"{QDRANT_URL}/collections/{COLLECTION}"


def normaliser(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", texte.casefold()).replace("ـ", "")
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", texte, re.UNICODE))


def termes(texte: str) -> set[str]:
    mots = normaliser(texte).split()
    return set(mots) | {f"{a} {b}" for a, b in zip(mots, mots[1:])}


_FREQUENCE = Counter(t for ex in CORPUS for t in termes(ex["texte"]))
_INDICES = {mot: i for i, mot in enumerate(sorted(_FREQUENCE))}


def sparse(texte: str) -> dict:
    """Vecteur creux TF-IDF normalisé, fréquence binaire des mots et bigrammes."""
    mots = sorted(termes(texte) & _INDICES.keys())
    poids = [math.log((1 + len(CORPUS)) / (1 + _FREQUENCE[m])) for m in mots]
    norme = math.hypot(*poids) or 1
    return {"indices": [_INDICES[m] for m in mots], "values": [p / norme for p in poids]}


async def encoder(client: httpx.AsyncClient, textes: list[str]) -> list[list[float]]:
    r = await client.post(f"{OLLAMA_URL}/api/embed", json={
        "model": EMBED_MODEL, "input": textes, "truncate": False,
        "options": {"num_ctx": 2048},
    })
    vecteurs = r.raise_for_status().json()["embeddings"]
    if len(vecteurs) != len(textes) or any(len(v) != DIMENSION for v in vecteurs):
        raise ValueError("Dimensions BGE-M3 inattendues")
    return vecteurs


async def indexer(client: httpx.AsyncClient) -> None:
    info = await client.get(BASE)
    if info.status_code == 404:
        creation = await client.put(BASE, json={
            "vectors": {"bge": {"size": DIMENSION, "distance": "Cosine"}},
            "sparse_vectors": {"mots": {}},
        })
        creation.raise_for_status()
    else:
        info.raise_for_status()
        compte = await client.post(f"{BASE}/points/count", json={"exact": True})
        if compte.raise_for_status().json()["result"]["count"] == len(CORPUS):
            return

    for debut in range(0, len(CORPUS), 16):
        lot = CORPUS[debut:debut + 16]
        vecteurs = await encoder(client, [ex["texte"] for ex in lot])
        points = [
            {"id": debut + i, "payload": ex,
             "vector": {"bge": vecteurs[i], "mots": sparse(ex["texte"])}}
            for i, ex in enumerate(lot)
        ]
        ajout = await client.put(f"{BASE}/points?wait=true", json={"points": points})
        ajout.raise_for_status()


async def rechercher(client: httpx.AsyncClient, texte: str) -> list[dict]:
    """Fusion réciproque des rangs dans Qdrant, avant tout appel à Qwen."""
    vecteur, = await encoder(client, [texte])
    mots = sparse(texte)
    requete = {"query": vecteur, "using": "bge", "limit": 20}
    if mots["indices"]:
        requete = {
            "prefetch": [requete, {"query": mots, "using": "mots", "limit": 20}],
            "query": {"fusion": "rrf"},
        }
    r = await client.post(f"{BASE}/points/query", json={
        **requete, "limit": 8, "with_payload": True, "with_vector": False,
    })
    points = r.raise_for_status().json()["result"]["points"]
    # Ne transmettre à Qwen que des exemples du corpus figé, jamais du texte arbitraire.
    candidats = []
    for point in points:
        index = point["id"]
        if not isinstance(index, int) or not 0 <= index < len(CORPUS) or point["payload"] != CORPUS[index]:
            raise ValueError("Exemple inattendu")
        candidats.append(CORPUS[index])
    if not candidats:
        raise ValueError("Aucun exemple indexé")
    return candidats
