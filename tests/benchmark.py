"""Mesurer 20 requêtes FastAPI séquentielles avec le vrai modèle Ollama."""

import csv
import math
import statistics
import sys
from pathlib import Path
from time import perf_counter

import httpx

from api.classification import OLLAMA_MODEL, Classement


def main() -> int:
    with Path(__file__).with_name("messages_fr.csv").open(encoding="utf-8") as fichier:
        cas = list(csv.DictReader(fichier))

    sortie = csv.writer(sys.stdout, lineterminator="\n")
    sortie.writerow(["id", "modele", "texte", "attendu", "obtenu", "http", "correct", "duree_ms"])
    durees = []
    succes = 0
    erreurs = 0
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=70, trust_env=False) as client:
        client.get("/health").raise_for_status()
        for ligne in cas:
            attendu = Classement(situation=ligne["attendu"]).situation
            debut = perf_counter()
            obtenu = ""
            statut = ""
            try:
                reponse = client.post("/classer", json={"texte": ligne["texte"]})
                statut = reponse.status_code
                reponse.raise_for_status()
                obtenu = Classement.model_validate_json(reponse.content).situation
            except (httpx.HTTPError, ValueError):
                erreurs += 1
            duree = round((perf_counter() - debut) * 1000, 1)
            if obtenu:
                durees.append(duree)
            succes += obtenu == attendu
            sortie.writerow([ligne["id"], OLLAMA_MODEL, ligne["texte"], attendu,
                              obtenu, statut, int(obtenu == attendu), duree])
            sys.stdout.flush()

    print(f"{OLLAMA_MODEL} — {succes}/{len(cas)} corrects, {erreurs} erreurs techniques.",
          file=sys.stderr)
    if durees:
        p95 = sorted(durees)[math.ceil(0.95 * len(durees)) - 1]
        print(f"Réponses valides : moyenne {statistics.mean(durees):.1f} ms, "
              f"médiane {statistics.median(durees):.1f} ms, p95 {p95} ms.", file=sys.stderr)
    return int(erreurs > 0)


if __name__ == "__main__":
    sys.exit(main())
