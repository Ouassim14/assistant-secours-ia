"""Démonstration (S1-10) : rejoue « il est tombé et ne répond pas » jusqu'au bilan.

    python tests/demo_parcours.py                                # via Nginx, https://127.0.0.1:8443
    python tests/demo_parcours.py --url http://127.0.0.1:8000    # via api/dev.py

Bibliothèque standard uniquement. En HTTPS, le certificat de l'autorité locale est lu
dans le conteneur Nginx (docker compose cp), sans modifier la confiance du système.
Texte fictif : aucune donnée réelle.
"""

import argparse
import http.cookiejar
import json
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# Réponse choisie pour chaque question : parcours « inconscience » puis arrêt cardiaque.
REPONSES = {
    "repond_il": "non",
    "respire_t_il": "oui",
    "traumatisme_possible": "non",
    "besoin_aide": "oui",
    "choix_situation": "inconscience",
}
RESPIRATION_SURVEILLEE = "anormale"  # 2e question sur la respiration : bascule vers l'arrêt cardiaque


def certificat_local() -> str:
    dossier = Path(tempfile.mkdtemp(prefix="secours-demo-"))
    chemin = dossier / "ca.pem"
    subprocess.run(["docker", "compose", "cp", "nginx:/etc/nginx/local/ca.pem", str(chemin)],
                   check=True, capture_output=True)
    return str(chemin)


class Client:
    def __init__(self, base: str, cacert: str | None):
        contexte = ssl.create_default_context(cafile=cacert) if base.startswith("https") else None
        self.base = base.rstrip("/")
        self.ouvreur = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=contexte) if contexte else urllib.request.HTTPHandler(),
        )

    def appeler(self, methode: str, chemin: str, corps: dict | None = None):
        donnees = json.dumps(corps).encode() if corps is not None else None
        requete = urllib.request.Request(self.base + chemin, data=donnees, method=methode,
                                         headers={"Content-Type": "application/json"} if donnees else {})
        debut = time.perf_counter()
        try:
            with self.ouvreur.open(requete, timeout=90) as reponse:
                statut, contenu = reponse.status, reponse.read()
        except urllib.error.HTTPError as erreur:
            statut, contenu = erreur.code, erreur.read()
        duree = (time.perf_counter() - debut) * 1000
        try:
            return statut, json.loads(contenu or b"null"), duree
        except json.JSONDecodeError:
            return statut, contenu.decode(errors="replace"), duree


def afficher(numero: int, c: dict, duree: float) -> None:
    boutons = ", ".join(b["id"] for b in c["boutons"]) or "—"
    print(f"\n[{numero}] {c['etape_id']}  (situation : {c['situation']}, {duree:.0f} ms)")
    print(f"    {c['consigne']}")
    if c.get("question"):
        print(f"    Question : {c['question']}")
    print(f"    Source : {c['source']['organisme']} – {c['source']['reference']}")
    print(f"    Boutons : {boutons}{'   [repli]' if c.get('repli') else ''}{'   [fin]' if c['fin'] else ''}")


def choisir(c: dict, deja_respire: bool) -> str:
    ids = [b["id"] for b in c["boutons"]]
    souhait = REPONSES.get(c.get("question_id"))
    if c.get("question_id") == "respire_t_il" and deja_respire:
        souhait = RESPIRATION_SURVEILLEE
    return souhait if souhait in ids else ids[0]


def main() -> int:
    parametres = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parametres.add_argument("--url", default="https://127.0.0.1:8443")
    parametres.add_argument("--cacert", help="certificat de l'autorité locale (sinon lu dans Nginx)")
    parametres.add_argument("--texte", default="Il est tombé et ne répond pas.")
    parametres.add_argument("--langue", default="fr", choices=["fr", "ar", "ary"])
    args = parametres.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    cacert = args.cacert or (certificat_local() if args.url.startswith("https") else None)
    client = Client(args.url, cacert)

    statut, page, _ = client.appeler("GET", "/")
    print(f"Page servie : HTTP {statut}")
    statut, session, _ = client.appeler("POST", "/api/session", {"langue": args.langue})
    if statut != 200:
        print(f"Session refusée : HTTP {statut} {session}")
        return 1
    print(f"Session anonyme créée (cookie HttpOnly), expire le {session['expire_le']}")
    print(f"Témoin : « {args.texte} »")

    statut, c, duree = client.appeler("POST", "/api/message", {"texte": args.texte})
    if statut != 200:
        print(f"Message refusé : HTTP {statut} {c}")
        return 1
    numero, deja_respire = 1, False
    afficher(numero, c, duree)
    while not c["fin"] and numero < 25:
        if c.get("etape_id") == "repli.service":
            print("\nService des consignes indisponible : arrêt de la démonstration (les numéros restent affichés).")
            break
        reponse = choisir(c, deja_respire)
        deja_respire |= c.get("question_id") == "respire_t_il"
        print(f"    → le témoin appuie sur « {reponse} »")
        statut, c, duree = client.appeler("POST", "/api/reponse", {"etape_id": c["etape_id"], "reponse": reponse})
        if statut != 200:
            print(f"Réponse refusée : HTTP {statut} {c}")
            return 1
        numero += 1
        afficher(numero, c, duree)

    statut, bilan, _ = client.appeler("GET", "/api/bilan")
    print("\nBilan à donner aux secours :")
    for cle, valeur in bilan.items():
        print(f"    {cle:<13} {valeur}")
    return 0 if statut == 200 and c["fin"] else 1


if __name__ == "__main__":
    sys.exit(main())
