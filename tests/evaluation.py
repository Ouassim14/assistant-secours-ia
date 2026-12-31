"""Évaluation sur 180 messages, via le vrai service FastAPI. CSV sur stdout."""

import asyncio
import csv
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

import httpx

from api.classification import Classement, OLLAMA_MODEL, SITUATIONS
from api.exemples import LANGUES
from api.recherche import CORPUS, normaliser


def lire_cas() -> list[dict]:
    with Path(__file__).with_name("messages_s2.csv").open(encoding="utf8") as f:
        cas = list(csv.DictReader(f))
    effectifs = Counter((c["attendu"], c["langue"]) for c in cas)
    attendus = {(s, langue): 10 for s in SITUATIONS[:6] for langue in LANGUES}
    textes = {normaliser(c["texte"]) for c in cas}
    if effectifs != attendus or len(textes) != 180 or len({c["id"] for c in cas}) != 180:
        raise ValueError("Les 18 groupes doivent chacun contenir dix cas distincts")
    if textes.intersection(normaliser(c["texte"]) for c in CORPUS):
        raise ValueError("Recoupement entre index et évaluation")
    return cas


async def main() -> int:
    cas = lire_cas()
    limite = asyncio.Semaphore(4)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", timeout=70, trust_env=False) as client:
        (await client.get("/health")).raise_for_status()

        async def essai(c):
            async with limite:
                debut = perf_counter()
                obtenu, code = "", 0
                try:
                    r = await client.post("/classer", json={"texte": c["texte"]})
                    code = r.status_code
                    r.raise_for_status()
                    obtenu = Classement.model_validate_json(r.content).situation
                except (httpx.HTTPError, ValueError):
                    pass
                return {**c, "modele": OLLAMA_MODEL, "obtenu": obtenu, "http": code,
                        "correct": int(obtenu == c["attendu"]),
                        "duree_ms": round(1000 * (perf_counter() - debut), 1)}

        lignes = await asyncio.gather(*(essai(c) for c in cas))
    sortie = csv.DictWriter(sys.stdout, fieldnames=list(lignes[0]), lineterminator="\n")
    sortie.writeheader()
    sortie.writerows(lignes)
    scores = {s: sum(c["correct"] for c in lignes if c["attendu"] == s) for s in SITUATIONS[:6]}
    print(scores, file=sys.stderr)
    return int(min(scores.values()) < 27 or not all(c["obtenu"] for c in lignes))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
