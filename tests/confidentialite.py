"""Essai local sur données fictives. Capture d'en-têtes, jamais de charge utile."""

import csv
import ipaddress
import json
import re
import subprocess
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from charge import certificat, parcours

ICI = Path(__file__).resolve().parent
SERVICES = ("nginx", "api", "ollama", "qdrant")


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", timeout=45,
    ).stdout.strip()


class DepartImmediat:
    def wait(self, timeout):
        pass


def main():
    with (ICI / "confidentialite.csv").open(encoding="utf8") as f:
        cas = list(csv.DictReader(f))
    if len(cas) != 30:
        raise ValueError("Il faut 30 témoins fictifs")
    contexte = certificat()
    ids = {s: docker("compose", "ps", "-q", s) for s in SERVICES}
    if not all(ids.values()):
        raise RuntimeError("Les quatre services sont requis")
    infos = json.loads(docker("inspect", *ids.values()))
    internes = {"127.0.0.1", "127.0.0.11", "::1"}
    for conteneur in infos:
        for reseau in conteneur["NetworkSettings"]["Networks"].values():
            internes.update((reseau["IPAddress"], reseau.get("GlobalIPv6Address", "")))
    debut = datetime.now(timezone.utc).isoformat()
    sondes = {}
    mesures = {}
    with ExitStack() as nettoyage:
        for service, identifiant in ids.items():
            nom = "secours-capture-" + uuid4().hex[:10]
            docker("run", "-d", "--name", nom, "--network", "container:" + identifiant,
                   "--read-only", "--cap-drop", "ALL", "--cap-add", "NET_RAW",
                   "secours-capture:s2", "-p", "-l", "-nn", "-t", "-q", "-i", "any",
                   "-s", "96", "-Q", "out", "ip or ip6")
            nettoyage.callback(docker, "rm", "-f", nom)
            sondes[service] = nom
        for nom in sondes.values():
            if "listening on" not in docker("logs", nom):
                raise RuntimeError("Capture indisponible. Vérifier l'image secours-capture:s2")
        for numero, cas_test in enumerate(cas, 1):
            lignes, termine = parcours(numero, DepartImmediat(), contexte, "127.0.0.1", cas_test["texte"])
            if not termine:
                raise RuntimeError(f"Parcours incomplet pour le cas {numero}, dernier statut {lignes[-1:]}")
            # Sept requêtes par parcours. Respecter la limite par IP du proxy.
            time.sleep(0.4)
        time.sleep(1)
        for service, nom in sondes.items():
            docker("stop", "--signal", "SIGINT", "-t", "5", nom)
            extrait = docker("logs", nom)
            if not re.search(r"\b0 packets dropped by kernel", extrait):
                raise RuntimeError(f"Capture incomplète pour {service}")
            nombre, externes = 0, 0
            for ligne in extrait.splitlines():
                if " > " not in ligne:
                    continue
                nombre += 1
                source, cible = ligne.split(" > ", 1)
                # Les réponses du proxy aux clients ne sont pas des requêtes sortantes.
                if service == "nginx" and source.endswith((".80", ".443")):
                    continue
                adresse = cible.split(": ", 1)[0].rstrip(":")
                if "." in adresse and (":" in adresse or adresse.count(".") == 4):
                    adresse = adresse.rsplit(".", 1)[0]
                if str(ipaddress.ip_address(adresse)) not in internes:
                    externes += 1
            if not nombre:
                raise RuntimeError(f"Capture vide pour {service}")
            mesures[service] = {"paquets_sortants": nombre, "externes": externes}
    journaux = docker("compose", "logs", "--no-color", "--since", debut, *SERVICES)
    if not journaux:
        raise RuntimeError("Absence de journaux, contrôle impossible")
    fuites = sum(any(mot in journaux for mot in [*c["nom"].split(), c["numero"]]) for c in cas)
    rapport = {"debut_utc": debut, "parcours": len(cas), "traces_identifiantes": fuites, "capture": mesures}
    contenu = json.dumps(rapport, indent=2, ensure_ascii=False)
    print(contenu)
    (ICI / "confidentialite_s2.json").write_text(contenu + "\n", encoding="utf8")
    return int(fuites > 0 or any(m["externes"] for m in mesures.values()))


if __name__ == "__main__":
    raise SystemExit(main())
