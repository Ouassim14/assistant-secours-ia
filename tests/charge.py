"""Dix clients HTTPS indépendants. Exécuter sur l'hôte après docker compose up --wait."""

import argparse
import csv
import json
import math
import ssl
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
from pathlib import Path
from threading import Barrier
from urllib.parse import urlencode

DOSSIER = Path(__file__).resolve().parent
CLIENTS = 10


def certificat():
    ca = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "nginx", "cat", "/etc/nginx/local/ca.pem"],
        text=True,
    )
    return ssl.create_default_context(cadata=ca)


def parcours(numero, depart, contexte, hote, texte):
    lignes = []
    cookies = SimpleCookie()
    connexion = HTTPSConnection(hote, port=8443, context=contexte, timeout=35)

    def appel(route, **donnees):
        url = "/api/" + route
        methode = "POST"
        corps = json.dumps(donnees, ensure_ascii=False).encode()
        if route == "bilan":
            url += "?" + urlencode(donnees)
            methode, corps = "GET", None
        entetes = {"Content-Type": "application/json"}
        if cookies:
            entetes["Cookie"] = cookies.output(header="", sep=";").strip()
        debut = time.perf_counter()
        connexion.request(methode, url, corps, entetes)
        r = connexion.getresponse()
        resultat = r.read()
        duree = round(1000 * (time.perf_counter() - debut), 1)
        lignes.append((numero, route, r.status, duree))
        if r.status != 200:
            raise RuntimeError(f"{route} HTTP {r.status}")
        if r.getheader("Set-Cookie"):
            cookies.load(r.getheader("Set-Cookie"))
        return json.loads(resultat)

    try:
        sid = appel("session", langue="fr")["session_id"]
        depart.wait(timeout=25)
        etape = appel("message", session_id=sid, texte=texte)
        for _ in range(30):
            if etape["fin"]:
                break
            boutons = [b["id"] for b in etape["boutons"]]
            if "conscience" in etape["etape_id"] and etape["etape_id"].endswith(".conscience"):
                choix = "non"
            elif etape["etape_id"].endswith(".respiration"):
                choix = "oui" if numero % 2 else "non"
            else:
                choix = boutons[0]
            if choix not in boutons:
                raise RuntimeError("Bouton absent du parcours")
            etape = appel("reponse", session_id=sid, etape_id=etape["etape_id"], reponse=choix)
        if not etape["fin"]:
            raise RuntimeError("Parcours non terminé")
        bilan = appel("bilan", session_id=sid)
        if not {"conscience", "respiration", "mecanisme", "localisation", "situation"} <= bilan.keys():
            raise RuntimeError("Bilan incomplet")
        return lignes, True
    except Exception as exc:
        print(f"Client {numero} interrompu ({type(exc).__name__})")
        return lignes, False
    finally:
        connexion.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hote", default="127.0.0.1", help="IP locale de Nginx présente dans le certificat")
    parser.add_argument("--sortie", type=Path, default=DOSSIER / "charge_s2.csv")
    args = parser.parse_args()
    contexte = certificat()
    with (DOSSIER / "messages_s2.csv").open(encoding="utf8") as f:
        messages = [c["texte"] for c in csv.DictReader(f)
                    if c["langue"] == "fr" and c["attendu"] == "inconscience"]
    depart = Barrier(CLIENTS)
    with ThreadPoolExecutor(max_workers=CLIENTS) as groupe:
        travaux = [groupe.submit(parcours, i, depart, contexte, args.hote, texte)
                   for i, texte in enumerate(messages, 1)]
        resultats = [t.result() for t in travaux]
    lignes = [ligne for lot, _ in resultats for ligne in lot]
    termines = sum(ok for _, ok in resultats)
    with args.sortie.open("w", encoding="utf8", newline="") as sortie:
        fichier = csv.writer(sortie)
        fichier.writerow(["client", "route", "http", "duree_ms"])
        fichier.writerows(lignes)
    print(f"{termines}/{CLIENTS} bilans obtenus")
    for cible in ["message", "reponse", "ecrit", "total"]:
        routes = {"ecrit": {"message", "reponse"}, "total": {"session", "message", "reponse", "bilan"}}
        temps = sorted(ms for _, route, _, ms in lignes if route in routes.get(cible, {cible}))
        if temps:
            p95 = temps[math.ceil(len(temps) * 0.95) - 1]
            print(f"{cible} n={len(temps)} p50={statistics.median(temps):.1f} p95={p95} max={max(temps)} ms")
    print("Voix non mesurée par ce client HTTP. La mesure nécessite la lecture audio effective.")
    ecrit = [ms for _, route, _, ms in lignes if route in {"message", "reponse"}]
    return int(termines != CLIENTS or sum(ms <= 3000 for ms in ecrit) < 0.95 * len(ecrit))


if __name__ == "__main__":
    raise SystemExit(main())
