"""Tests de la voix (lot C, S2-C4) : route /api/voix et service voice/, sans vrai modèle."""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from api import parcours, voix
from api.main import app

AUDIO = b"\x1aE\xdf\xa3" + b"0" * 200  # début d'un fichier WebM, contenu fictif


class TestRouteVoix(unittest.TestCase):
    def setUp(self):
        parcours.SESSIONS.clear()
        self.addCleanup(parcours.SESSIONS.clear)
        self.client = TestClient(app)
        self.client.post("/api/session", json={"langue": "ary"})

    def envoyer(self, corps=AUDIO, type_audio="audio/webm;codecs=opus", **params):
        return self.client.post("/api/voix", content=corps, headers={"Content-Type": type_audio}, params=params)

    def test_sans_service_configure_voix_indisponible(self):
        with patch.dict("os.environ", {"VOICE_URL": ""}):
            r = self.envoyer()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["erreur"]["code"], "voix_indisponible")

    def test_transcription_par_le_service_local(self):
        reponse = httpx.Response(200, request=httpx.Request("POST", "http://voice:9000/transcrire"),
                                 json={"texte": "  Il est tombé  "})
        with patch.dict("os.environ", {"VOICE_URL": "http://voice:9000"}), \
                patch.object(httpx.AsyncClient, "post", AsyncMock(return_value=reponse)) as post:
            r = self.envoyer()
        self.assertEqual(r.json(), {"texte": "Il est tombé"})
        appel = post.await_args
        self.assertEqual(appel.args, ("http://voice:9000/transcrire",))
        self.assertEqual(appel.kwargs["params"], {"langue": "ar"})  # darija -> modèle arabe
        self.assertEqual(appel.kwargs["content"], AUDIO)

    def test_service_en_panne(self):
        with patch.dict("os.environ", {"VOICE_URL": "http://voice:9000"}), \
                patch.object(httpx.AsyncClient, "post", AsyncMock(side_effect=httpx.ConnectError("x"))):
            r = self.envoyer()
        self.assertEqual((r.status_code, r.json()["erreur"]["code"]), (503, "voix_indisponible"))

    def test_audio_illisible_nest_pas_une_panne(self):
        """Le service répond 422 : le témoin peut réessayer, la voix n'est pas « indisponible »."""
        reponse = httpx.Response(422, request=httpx.Request("POST", "http://voice:9000/transcrire"),
                                 json={"erreur": {"code": "audio_invalide", "message": "Transcription impossible."}})
        with patch.dict("os.environ", {"VOICE_URL": "http://voice:9000"}), \
                patch.object(httpx.AsyncClient, "post", AsyncMock(return_value=reponse)):
            r = self.envoyer()
        self.assertEqual((r.status_code, r.json()["erreur"]["code"]), (422, "audio_invalide"))

    def test_entrees_refusees(self):
        for corps, type_audio, statut in ((AUDIO, "text/plain", 415), (b"", "audio/webm", 422),
                                          (b"0" * (voix.TAILLE_MAX_AUDIO + 1), "audio/webm", 413)):
            with self.subTest(statut=statut):
                self.assertEqual(self.envoyer(corps, type_audio).status_code, statut)

    def test_sans_jeton_401(self):
        r = TestClient(app).post("/api/voix", content=AUDIO, headers={"Content-Type": "audio/webm"})
        self.assertEqual((r.status_code, r.json()["erreur"]["code"]), (401, "non_autorise"))


# L'image Docker de l'API ne contient pas voice/ : ces tests ne tournent que depuis le dépôt.
@unittest.skipUnless(importlib.util.find_spec("voice") is not None, "voice/ absent (image Docker de l'API)")
class TestServiceVoice(unittest.TestCase):
    def setUp(self):
        from voice import app as service

        self.service = service
        self.modele = SimpleNamespace(transcribe=lambda audio, **options: (
            [SimpleNamespace(text=" Il ne "), SimpleNamespace(text="répond pas ")], options))
        self.enterContext(patch.object(service, "modele", lambda: self.modele))
        self.client = TestClient(service.app)

    def test_transcrit_en_memoire(self):
        r = self.client.post("/transcrire", params={"langue": "ar"}, content=AUDIO)
        self.assertEqual(r.json(), {"texte": "Il ne répond pas"})

    def test_langue_inconnue_ramenee_au_francais(self):
        options = {}
        self.modele.transcribe = lambda audio, **o: (options.update(o) or [], None)
        self.client.post("/transcrire", params={"langue": "en"}, content=AUDIO)
        self.assertEqual(options["language"], "fr")

    def test_audio_vide_ou_illisible(self):
        self.assertEqual(self.client.post("/transcrire", content=b"").status_code, 422)
        self.modele.transcribe = lambda *a, **o: (_ for _ in ()).throw(RuntimeError("secret"))
        r = self.client.post("/transcrire", content=AUDIO)
        self.assertEqual(r.status_code, 422)
        self.assertNotIn("secret", r.text)


if __name__ == "__main__":
    unittest.main()
