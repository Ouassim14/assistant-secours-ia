import csv
import json
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import httpx

from api.classification import OLLAMA_MODEL, OLLAMA_URL, Classement, Message
from api.exemples import EXEMPLES
from api.main import app, demarrage
from api.recherche import CORPUS
from tests.evaluation import lire_cas


SITUATIONS = ("inconscience", "arret_cardiaque", "etouffement", "hemorragie",
              "brulure", "avc", "ambigu", "hors_perimetre")


def reponse_ollama(contenu: str, **champs) -> httpx.Response:
    return httpx.Response(
        200,
        request=httpx.Request("POST", f"{OLLAMA_URL}/api/chat"),
        json={
            "done": True,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": contenu},
            **champs,
        },
    )


class TestClassement(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        )
        self.ollama = self.enterContext(patch.object(httpx.AsyncClient, "post"))
        self.recherche = self.enterContext(patch("api.classification.rechercher", return_value=CORPUS[:3]))
        self.indexation = self.enterContext(patch("api.main.indexer"))
        self.ingestion = self.enterContext(patch("api.main.ingest_all_protocols"))

    async def classer(self):
        return await self.client.request("POST", "/classer", json={"texte": "Message du témoin"})

    async def test_demarrage_attend_un_classement_valide(self):
        self.ollama.return_value = reponse_ollama('{"situation":"hors_perimetre"}')
        async with demarrage(app):
            self.ollama.assert_awaited_once()
            self.indexation.assert_awaited_once()
            self.ingestion.assert_awaited_once()
            self.assertTrue(self.ollama.await_args.kwargs["json"]["messages"])

    async def test_huit_sorties_et_requete_structuree(self):
        for situation in SITUATIONS:
            with self.subTest(situation=situation):
                attendu = {"situation": situation}
                self.recherche.return_value = [dict(texte="Exemple", situation=situation)]
                self.ollama.return_value = reponse_ollama(json.dumps(attendu))
                resultat = await self.classer()
                self.assertEqual(resultat.status_code, 200)
                self.assertEqual(resultat.json(), attendu)
        appel = self.ollama.await_args
        self.assertEqual(appel.args, (f"{OLLAMA_URL}/api/chat",))
        corps = appel.kwargs["json"]
        self.assertEqual(corps["model"], OLLAMA_MODEL)
        self.assertFalse(corps["stream"])
        self.assertEqual(Classement.model_json_schema()["properties"]["situation"]["enum"], list(SITUATIONS))
        self.assertEqual(set(corps["format"]["properties"]["situation"]["enum"]), {"ambigu", "hors_perimetre"})
        self.assertFalse(corps["format"]["additionalProperties"])
        self.assertEqual(corps["messages"][-1]["role"], "user")
        self.assertIn("Exemple => hors_perimetre", corps["messages"][-1]["content"])
        self.assertTrue(corps["messages"][-1]["content"].endswith("Message du témoin =>"))

    async def test_rejet_des_sorties_non_conformes_sans_divulgation(self):
        for contenu in (
            "texte libre confidentiel",
            '{}',
            '{"situation":"fracture"}',
            '{"situation":"avc"}',  # situation connue mais hors des candidats proposés
            '{"situation":"arrêt cardiaque"}',
            '{"situation":"ambigu","consigne":"confidentiel"}',
            '{"situation":["inconscience","ambigu"]}',
            '{"situation":"ambigu"} puis du texte confidentiel',
        ):
            with self.subTest(contenu=contenu):
                self.ollama.return_value = reponse_ollama(contenu)
                resultat = await self.classer()
                self.assertEqual(resultat.status_code, 502)
                self.assertEqual(resultat.json()["erreur"]["code"], "sortie_invalide")
                self.assertNotIn("confidentiel", resultat.text)

    async def test_sortie_tronquee_ou_enveloppe_invalide(self):
        for champs in ({"done": False}, {"done_reason": "length"}, {"message": {}}):
            with self.subTest(champs=champs):
                self.ollama.return_value = reponse_ollama('{"situation":"ambigu"}', **champs)
                self.assertEqual((await self.classer()).status_code, 502)

    async def test_aucun_classement_en_cas_de_panne(self):
        for exception in (httpx.ConnectError, httpx.ReadTimeout, TimeoutError):
            with self.subTest(exception=exception):
                self.ollama.side_effect = exception("confidentiel")
                resultat = await self.classer()
                self.assertEqual(resultat.status_code, 503)
                self.assertNotIn("situation", resultat.json())
                self.assertNotIn("confidentiel", resultat.text)

    async def test_entree_invalide_jamais_transmise(self):
        for corps in ({}, {"texte": "  "}, {"texte": 123}, {"texte": "x" * 501},
                      {"texte": "confidentiel", "position": {}}):
            with self.subTest(champs=corps.keys()):
                resultat = await self.client.request("POST", "/classer", json=corps)
                self.assertEqual(resultat.status_code, 422)
                self.assertNotIn("confidentiel", resultat.text)
        self.ollama.assert_not_awaited()

    def test_corpus_equilibre(self):
        with Path(__file__).with_name("messages_fr.csv").open(encoding="utf-8") as fichier:
            cas = list(csv.DictReader(fichier))
        self.assertEqual(len({c["id"] for c in cas}), 20)
        self.assertEqual(len({Message(texte=c["texte"]).texte for c in cas}), 20)
        self.assertEqual(Counter(c["attendu"] for c in cas), {s: 5 for s in ("inconscience", "arret_cardiaque", "ambigu", "hors_perimetre")})
        self.assertEqual(set(EXEMPLES), set(SITUATIONS))
        exemples = {ex["texte"] for ex in CORPUS}
        self.assertTrue(exemples.isdisjoint(c["texte"] for c in cas))
        self.assertEqual(len(lire_cas()), 180)
