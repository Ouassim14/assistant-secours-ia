"""Tests de l'API du parcours (lot C, sprints 1 et 2). Textes fictifs, aucun appel réseau."""

import asyncio
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from api import parcours
from api.adaptateur import Etape, ParcoursFiches, ParcoursFictif
from api.classification import Classement, ModeleIndisponible, SortieInvalide
from api.graph.retrieval import ProtocolNotValidated
from api.graph.schemas import ProtocolDocument, ProtocolStep
from api.main import app

RACINE = Path(__file__).parents[1]
# L'image Docker de l'API ne contient pas web/ : ces tests ne tournent que depuis le dépôt.
AVEC_WEB = unittest.skipUnless((RACINE / "web" / "i18n.js").exists(), "web/ absent (image Docker de l'API)")
CHAMPS_BILAN = {"conscience", "respiration", "mecanisme", "localisation", "situation"}
BOUTONS_CONTRAT = {"oui", "non", "ne_sait_pas", "anormale", "fait", "reessayer", "aucune",
                   *parcours.CHOIX_SITUATIONS,
                   # fiches étouffement et brûlure (lot B, S2-B2)
                   "liberee", "persiste", "inconscient", "thermique", "chimique", "electrique"}


class BaseApi(unittest.TestCase):
    """Classement simulé, parcours fictif ; le démarrage du lot A (Ollama) n'est pas exécuté."""

    situation_classee = "inconscience"

    def setUp(self):
        self.classement = AsyncMock(return_value=Classement(situation=self.situation_classee))
        self.enterContext(patch.object(parcours, "classer", self.classement))
        self.enterContext(patch.object(parcours, "PARCOURS", self.parcours()))
        parcours.SESSIONS.clear()
        self.addCleanup(parcours.SESSIONS.clear)
        self.client = TestClient(app)

    def parcours(self):
        return ParcoursFictif()

    # Aides ---------------------------------------------------------------
    def session(self, langue="fr", client=None):
        r = (client or self.client).post("/api/session", json={"langue": langue})
        self.assertEqual(r.status_code, 200)
        return r.json()["session_id"]

    def message(self, texte="Une personne est au sol", **extra):
        return self.client.post("/api/message", json={"texte": texte, **extra})

    def reponse(self, etape_id, rep, **extra):
        return self.client.post("/api/reponse", json={"etape_id": etape_id, "reponse": rep, **extra})

    def suivre(self, *reponses):
        """Répond depuis l'étape en cours ; renvoie la dernière consigne."""
        c = self.client.get("/api/etape").json()["etape"]
        for rep in reponses:
            r = self.reponse(c["etape_id"], rep)
            self.assertEqual(r.status_code, 200, r.text)
            c = r.json()
            self.verifier_consigne(c)
        return c

    def bilan(self):
        return self.client.get("/api/bilan").json()

    def code(self, r):
        return r.json()["erreur"]["code"]

    def verifier_consigne(self, c):
        self.assertTrue({"etape_id", "situation", "consigne", "boutons", "source", "fin"} <= set(c))
        self.assertEqual(c["fin"], not c["boutons"])
        for b in c["boutons"]:
            self.assertEqual(set(b), {"id", "libelle"})
            self.assertIn(b["id"], BOUTONS_CONTRAT)


# --------------------------------------------------------------------------- #
# Sprint 1 : parcours, double clic, erreurs, position, classement
# --------------------------------------------------------------------------- #

class TestParcours(BaseApi):
    def test_parcours_complet_jusquau_bilan(self):
        self.session()
        gps = {"type": "gps", "lat": 35.7595, "lon": -5.834, "precision_m": 25}
        c = self.message(position=gps).json()
        self.verifier_consigne(c)
        self.assertEqual((c["etape_id"], c["situation"]), ("triage.repond_il", "inconscience"))
        self.assertEqual([b["id"] for b in c["boutons"]], ["oui", "non", "ne_sait_pas"])
        self.classement.assert_awaited_once()

        c = self.suivre("non", "anormale", "fait")
        self.assertEqual((c["etape_id"], c["situation"], c["fin"]), ("arret_cardiaque.etape_2", "arret_cardiaque", True))
        self.assertEqual(self.bilan(), {
            "conscience": "ne répond pas",
            "respiration": "respiration anormale",
            "mecanisme": "non renseigné",
            "localisation": "GPS 35.75950, -5.83400 (précision ± 25 m)",
            "situation": "arret_cardiaque",
        })

    def test_double_clic_ne_fait_pas_avancer(self):
        self.session()
        self.message()
        premier = self.reponse("triage.repond_il", "non")
        second = self.reponse("triage.repond_il", "non")
        self.assertEqual(premier.json(), second.json())
        self.assertEqual(second.json()["etape_id"], "triage.respire_t_il")

    def test_etape_id_arbitraire_ne_fait_jamais_sauter_detape(self):
        self.session()
        self.message()
        for etape_id in ("arret_cardiaque.etape_2", "inconscience.etape_3", "fin.repli", "x" * 64):
            c = self.reponse(etape_id, "fait").json()
            self.assertEqual(c["etape_id"], "triage.repond_il")
        self.assertEqual(self.bilan()["conscience"], "non renseigné")

    def test_second_message_ne_fait_pas_avancer(self):
        self.session()
        self.message()
        self.suivre("non")
        self.assertEqual(self.message("Il ne bouge pas").json()["etape_id"], "triage.respire_t_il")
        self.classement.assert_awaited_once()

    def test_reponse_invalide_sans_appeler_le_parcours(self):
        self.session()
        self.message()
        with patch.object(parcours.PARCOURS, "repondre", wraps=parcours.PARCOURS.repondre) as espion:
            for rep in ("Oui", "anormale", "fait", "inconnu"):  # « anormale » : respiration seulement
                r = self.reponse("triage.repond_il", rep)
                self.assertEqual((r.status_code, self.code(r)), (422, "reponse_invalide"))
            espion.assert_not_called()
        r = self.client.post("/api/reponse", json={"etape_id": "triage.repond_il"})
        self.assertEqual((r.status_code, self.code(r)), (422, "reponse_invalide"))

    def test_pas_de_message(self):
        self.session()
        for texte in ("", "   "):
            r = self.message(texte)
            self.assertEqual((r.status_code, self.code(r)), (422, "pas_de_message"))
        r = self.reponse("triage.repond_il", "non")
        self.assertEqual((r.status_code, self.code(r)), (409, "pas_de_message"))

    def test_bilan_non_renseigne(self):
        self.session()
        self.assertEqual(self.bilan(), {champ: "non renseigné" for champ in CHAMPS_BILAN})

    def test_position_repere_arrivee_apres_le_message(self):
        self.session()
        self.message()
        self.assertEqual(self.bilan()["localisation"], "non renseigné")
        self.reponse("triage.repond_il", "non", position={"type": "repere", "texte": "Devant la pharmacie"})
        self.assertEqual(self.bilan()["localisation"], "Repère : Devant la pharmacie")

    def test_position_invalide_ignoree_sans_bloquer(self):
        self.session()
        r = self.message(position={"type": "gps", "lat": 999, "lon": 0, "precision_m": 5})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.bilan()["localisation"], "non renseigné")

    def test_repli_si_la_classification_echoue(self):
        for panne in (ModeleIndisponible(), SortieInvalide(), RuntimeError("imprévu")):
            with self.subTest(panne=type(panne).__name__):
                self.classement.side_effect = panne
                self.session()
                c = self.message("Il est tombé").json()
                self.assertEqual((c["etape_id"], c["situation"]), ("triage.repond_il", "inconscience"))

    def test_aucun_texte_libre_conserve(self):
        sid = self.session()
        self.message("Texte privé du témoin")
        self.assertNotIn("Texte privé", repr(parcours.SESSIONS[sid]))

    def test_route_classer_du_lot_a_inchangee(self):
        r = self.client.post("/classer", json={})
        self.assertEqual((r.status_code, self.code(r)), (422, "message_invalide"))


# --------------------------------------------------------------------------- #
# S2-C1 : arbre du lot B
# --------------------------------------------------------------------------- #

def etapes_fictives_des_fiches() -> dict:
    """Structure réelle des fiches (questions, transitions), textes remplacés par [TEST]."""
    etapes = {}
    for protocol_id in parcours.CHOIX_SITUATIONS:
        document = ProtocolDocument.model_validate_json(
            (RACINE / "data" / "protocoles" / f"{protocol_id}.json").read_text(encoding="utf-8"))
        for step in document.steps:
            etapes[(protocol_id, step.step_id)] = step.model_copy(update={
                "text": f"[TEST] fiche {protocol_id} {step.step_id}",
                "source": step.source.model_copy(update={"organisme": "[TEST] source", "reference": "[TEST] réf."}),
            })
    return etapes


class TestArbreLotB(BaseApi):
    def setUp(self):
        self.etapes = etapes_fictives_des_fiches()
        self.lecture = AsyncMock(side_effect=lambda p, s: self.etapes[(p, s)])
        self.enterContext(patch("api.graph.decision.get_protocol_step", self.lecture))
        super().setUp()

    def parcours(self):
        from api.graph.decision import decide
        self.decide = AsyncMock(side_effect=decide)
        return ParcoursFiches(decide=self.decide, obtenir_etape=self.lecture)

    def demarrer(self):
        self.session()
        return self.message().json()

    def test_arret_cardiaque_complet(self):
        self.demarrer()
        c = self.suivre("non", "non")
        self.assertEqual(c["etape_id"], "arret_cardiaque.etape_1")
        self.assertEqual(c["consigne"], "[TEST] fiche arret_cardiaque etape_1")
        self.assertEqual(c["source"]["organisme"], "[TEST] source")
        self.assertIn("url", c["source"])
        self.assertEqual([b["id"] for b in c["boutons"]], ["fait"])
        c = self.suivre("fait", "fait", "fait", "fait")
        self.assertEqual((c["etape_id"], c["fin"], c["situation"]), ("arret_cardiaque.etape_5", True, "arret_cardiaque"))

    def test_inconscience_question_puis_respiration_anormale(self):
        self.demarrer()
        c = self.suivre("non", "oui")
        self.assertEqual(c["etape_id"], "inconscience.etape_1")
        self.assertEqual(c["question"], parcours.QUESTIONS["traumatisme_possible"])
        self.assertEqual([b["id"] for b in c["boutons"]], ["oui", "non", "ne_sait_pas"])
        c = self.suivre("non", "fait")
        self.assertEqual(c["etape_id"], "inconscience.etape_4")
        self.assertEqual([b["id"] for b in c["boutons"]], ["oui", "non", "anormale", "ne_sait_pas"])
        c = self.suivre("anormale")
        self.assertEqual((c["etape_id"], c["situation"]), ("arret_cardiaque.etape_1", "arret_cardiaque"))
        self.assertEqual(self.bilan()["mecanisme"], "pas de traumatisme signalé")
        self.assertEqual(self.bilan()["respiration"], "respiration anormale")

    def test_chaque_question_des_fiches_a_ses_boutons(self):
        """Tout bouton proposé correspond à une réponse prévue par le lot B, et inversement."""
        from api.adaptateur import BOUTONS_PAR_QUESTION, REPONSES_ARBRE
        from api.graph.schemas import _RESPONSES_BY_QUESTION
        for question, attendues in _RESPONSES_BY_QUESTION.items():
            with self.subTest(question=question):
                boutons = BOUTONS_PAR_QUESTION[question]
                self.assertEqual({REPONSES_ARBRE[b] for b in boutons}, set(attendues))
                for b in boutons:
                    self.assertIn(b, parcours.LIBELLES)

    def test_situation_consciente_classee_demande_dabord_si_elle_repond(self):
        for situation, premiers_boutons in (
            ("etouffement", ["oui", "non", "ne_sait_pas"]),
            ("hemorragie", ["oui", "non", "ne_sait_pas"]),
            ("brulure", ["thermique", "chimique", "electrique", "ne_sait_pas"]),
            ("avc", ["fait"]),
        ):
            with self.subTest(situation=situation):
                self.classement.return_value = Classement(situation=situation)
                c = self.demarrer()
                self.assertEqual(c["etape_id"], "triage.repond_il")  # aucun geste avant identification
                c = self.suivre("oui")
                self.assertEqual((c["etape_id"], c["situation"]), (f"{situation}.etape_1", situation))
                self.assertEqual(c["consigne"], f"[TEST] fiche {situation} etape_1")
                self.assertEqual([b["id"] for b in c["boutons"]], premiers_boutons)
                self.assertEqual(self.bilan()["conscience"], "répond")

    def test_situation_consciente_qui_ne_repond_pas_passe_a_la_respiration(self):
        self.classement.return_value = Classement(situation="hemorragie")
        self.demarrer()
        c = self.suivre("non")
        self.assertEqual(c["etape_id"], "triage.respire_t_il")
        c = self.suivre("non")
        self.assertEqual(c["etape_id"], "arret_cardiaque.etape_1")

    def test_etouffement_complet_jusqua_la_fin(self):
        self.classement.return_value = Classement(situation="etouffement")
        self.demarrer()
        c = self.suivre("oui", "non")  # répond ; ne tousse plus efficacement -> etape_3
        self.assertEqual(c["etape_id"], "etouffement.etape_3")
        self.assertEqual(c["question"], parcours.QUESTIONS["etat_obstruction"])
        self.assertEqual([b["id"] for b in c["boutons"]], ["liberee", "persiste", "inconscient", "ne_sait_pas"])
        c = self.suivre("liberee")
        self.assertEqual((c["etape_id"], c["fin"]), ("etouffement.etape_5", True))
        self.assertEqual(self.bilan()["situation"], "etouffement")

    def test_etouffement_perte_de_connaissance_mene_a_larret(self):
        self.classement.return_value = Classement(situation="etouffement")
        self.demarrer()
        c = self.suivre("oui", "oui", "inconscient")
        self.assertEqual((c["etape_id"], c["situation"]), ("arret_cardiaque.etape_1", "arret_cardiaque"))
        self.assertEqual(self.bilan()["conscience"], "ne répond pas")

    def test_choix_dune_situation_consciente_apres_ambiguite(self):
        self.classement.return_value = Classement(situation="ambigu")
        self.demarrer()
        c = self.suivre("oui", "brulure")
        self.assertEqual(c["etape_id"], "triage.repond_il")
        c = self.suivre("oui", "chimique")
        self.assertEqual(c["etape_id"], "brulure.etape_5")
        self.assertEqual(self.bilan()["situation"], "brulure")

    def test_reponse_dune_autre_fiche_refusee(self):
        self.classement.return_value = Classement(situation="brulure")
        self.demarrer()
        self.suivre("oui")
        r = self.reponse("brulure.etape_1", "liberee")
        self.assertEqual(r.json()["erreur"]["code"], "reponse_invalide")

    def test_session_garde_protocole_et_etape_et_appelle_larbre(self):
        sid = self.session()
        self.message()
        self.suivre("non", "oui", "ne_sait_pas")  # traumatisme incertain -> etape_3
        etape = parcours.SESSIONS[sid].etape
        self.assertEqual(dict(etape.interne), {"protocol_id": "inconscience", "step_id": "etape_3"})
        self.suivre("fait")
        self.assertEqual(self.decide.await_args.args[0],
                         {"protocol_id": "inconscience", "step_id": "etape_3", "step_response": "continuer"})

    def test_le_navigateur_ne_choisit_jamais_le_protocole(self):
        self.demarrer()
        self.suivre("non", "oui")
        r = self.reponse("inconscience.etape_1", "non", protocol_id="arret_cardiaque", step_id="etape_5")
        self.assertEqual(r.json()["etape_id"], "inconscience.etape_2")

    def test_etape_id_arbitraire_napelle_pas_larbre(self):
        self.demarrer()
        self.suivre("non", "oui")
        appels = self.decide.await_count
        for etape_id in ("inconscience.etape_4", "arret_cardiaque.etape_5", "triage.repond_il"):
            self.assertEqual(self.reponse(etape_id, "oui").json()["etape_id"], "inconscience.etape_1")
        r = self.reponse("inconscience.etape_1", "fait")  # pas un bouton de cette étape
        self.assertEqual(self.code(r), "reponse_invalide")
        self.assertEqual(self.decide.await_count, appels)

    def test_respiration_incertaine_apres_inconscience_mene_a_arret_cardiaque(self):
        self.demarrer()
        c = self.suivre("non", "oui", "non", "fait", "ne_sait_pas")
        self.assertEqual(c["etape_id"], "arret_cardiaque.etape_1")

    def test_fiche_non_validee_repli_prudent(self):
        self.lecture.side_effect = ProtocolNotValidated("inconscience")
        self.demarrer()
        c = self.suivre("non", "oui")
        self.assertEqual((c["etape_id"], c["repli"], c["fin"]), ("fin.repli", True, True))
        self.assertEqual(c["consigne"], parcours.TEXTE_REPLI)
        self.assertTrue(c["consigne"].startswith("[TEST]"))

    def test_qdrant_indisponible_puis_reprise(self):
        self.demarrer()
        self.suivre("non")
        self.lecture.side_effect = httpx.ConnectError("qdrant")
        c = self.suivre("non")
        self.assertEqual((c["etape_id"], c["repli"], c["fin"]), ("repli.service", True, False))
        self.assertEqual([b["id"] for b in c["boutons"]], ["reessayer"])
        self.assertEqual(self.suivre("reessayer")["etape_id"], "repli.service")
        self.lecture.side_effect = lambda p, s: self.etapes[(p, s)]
        self.assertEqual(self.suivre("reessayer")["etape_id"], "arret_cardiaque.etape_1")

    def test_fiches_non_chargees_dans_qdrant_repli_definitif(self):
        """Constaté en bout en bout : collection « protocoles » absente -> Qdrant répond 404."""
        requete = httpx.Request("POST", "http://qdrant:6333/collections/protocoles/points/scroll")
        for statut, attendu in ((404, "fin.repli"), (503, "repli.service")):
            with self.subTest(statut=statut):
                self.lecture.side_effect = httpx.HTTPStatusError(
                    "x", request=requete, response=httpx.Response(statut, request=requete))
                self.demarrer()
                self.assertEqual(self.suivre("non", "oui")["etape_id"], attendu)

    def test_traduction_de_fiche_relue_affichee_sinon_francais(self):
        """Fausse traduction au format proposé au lot B ; aucune consigne réelle."""
        revue = {"reviewer": "Relecteur fictif", "validated_at": "2027-01-01T10:00:00Z"}
        traductions = {
            "ar": {"text": "[TEST] ترجمة وهمية مراجَعة", "review": revue},
            "ary": {"text": "[TEST] ترجمة ما مراجعاش", "review": None},  # non relue : ignorée
        }

        async def lecture_traduite(p, s):
            etape = self.etapes[(p, s)]
            return SimpleNamespace(source=etape.source, translations=traductions)

        self.enterContext(patch.object(parcours, "PARCOURS",
                                       ParcoursFiches(decide=self.decide, obtenir_etape=lecture_traduite)))
        self.client.post("/api/session", json={"langue": "ar"})
        self.message()
        c = self.suivre("non", "non")
        self.assertEqual(c["etape_id"], "arret_cardiaque.etape_1")
        self.assertEqual((c["consigne"], c["langue_consigne"]), ("[TEST] ترجمة وهمية مراجَعة", "ar"))
        attendu_fr = ("[TEST] fiche arret_cardiaque etape_1", "fr")
        for langue in ("ary", "fr"):
            etape = self.client.post("/api/langue", json={"langue": langue}).json()["etape"]
            self.assertEqual((etape["consigne"], etape["langue_consigne"]), attendu_fr, langue)

    def test_traductions_incompletes_ignorees(self):
        from api.adaptateur import traductions_relues
        revue = {"reviewer": "R", "validated_at": "2027-01-01"}
        for brutes in ({"ar": {"text": "x"}}, {"ar": {"text": "", "review": revue}},
                       {"ar": {"text": "x", "review": {"reviewer": " ", "validated_at": "2027"}}},
                       {"en": {"text": "x", "review": revue}}, None):
            self.assertEqual(traductions_relues(SimpleNamespace(translations=brutes)), {}, brutes)
        self.assertEqual(traductions_relues(SimpleNamespace(translations={"ary": {"text": "x", "review": revue}})),
                         {"ary": "x"})
        self.assertEqual(traductions_relues(self.etapes[("inconscience", "etape_1")]), {})  # schéma actuel

    def test_fiche_a_relire_jamais_affichee(self):
        """Simuler une copie non validée, indépendamment de la validation du dépôt."""
        document = json.loads((RACINE / "data/protocoles/inconscience.json").read_text(encoding="utf-8"))
        etape_1 = document["steps"][0]
        point = {"payload": {**etape_1, "protocol_id": "inconscience", "status": "a_relire",
                             "validation": None}}
        qdrant = httpx.Response(200, request=httpx.Request("POST", "http://qdrant"),
                                json={"result": {"points": [point]}})
        from api.graph import decision
        from api.graph.retrieval import get_protocol_step
        self.enterContext(patch.object(decision, "get_protocol_step", get_protocol_step))
        self.enterContext(patch.object(parcours, "PARCOURS", ParcoursFiches()))
        self.enterContext(patch.object(httpx.AsyncClient, "post", AsyncMock(return_value=qdrant)))
        self.demarrer()
        c = self.suivre("non", "oui")
        self.assertEqual(c["etape_id"], "fin.repli")
        self.assertNotIn(etape_1["text"], json.dumps(c, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# S2-C2 : ambiguïté et hors périmètre
# --------------------------------------------------------------------------- #

class TestAmbiguite(BaseApi):
    situation_classee = "ambigu"

    def test_question_fermee_puis_six_situations(self):
        self.session()
        c = self.message("Vite, venez").json()
        self.assertEqual(c["etape_id"], "ambigu.question")
        self.assertEqual([b["id"] for b in c["boutons"]], ["oui", "non", "ne_sait_pas"])
        c = self.suivre("oui")
        self.assertEqual(c["etape_id"], "ambigu.choix")
        self.assertEqual([b["id"] for b in c["boutons"]],
                         ["inconscience", "arret_cardiaque", "etouffement", "hemorragie", "brulure", "avc", "aucune"])
        c = self.suivre("inconscience")
        self.assertEqual((c["etape_id"], c["situation"]), ("inconscience.etape_1", "inconscience"))

    def test_aucun_geste_avant_identification(self):
        lecture = AsyncMock(side_effect=AssertionError("aucune fiche avant identification"))
        self.enterContext(patch.object(parcours, "PARCOURS",
                                       ParcoursFiches(decide=AsyncMock(side_effect=AssertionError), obtenir_etape=lecture)))
        self.session()
        for c in (self.message().json(), self.suivre("ne_sait_pas")):
            self.assertTrue(c["consigne"].startswith("[TEST]"))
            self.assertEqual(c["source"], parcours.SOURCE_LOT_C.model_dump())
        lecture.assert_not_awaited()

    def test_situation_sans_fiche_repli_prudent(self):
        for choix in ("etouffement", "hemorragie", "brulure", "avc"):
            with self.subTest(choix=choix):
                self.session()
                self.message()
                c = self.suivre("oui", choix)
                self.assertEqual((c["etape_id"], c["repli"], c["fin"]), ("fin.repli", True, True))
                self.assertEqual(self.bilan()["situation"], choix)

    def test_fiche_choisie_non_validee_repli_prudent(self):
        self.enterContext(patch.object(parcours, "PARCOURS", ParcoursFiches(
            decide=AsyncMock(side_effect=ProtocolNotValidated("arret_cardiaque")), obtenir_etape=AsyncMock())))
        self.session()
        self.message()
        self.assertEqual(self.suivre("oui", "arret_cardiaque")["etape_id"], "fin.repli")

    def test_aucune_ou_non_suspend_le_guidage(self):
        for reponses in (("oui", "aucune"), ("non",)):
            with self.subTest(reponses=reponses):
                self.session()
                self.message(position={"type": "repere", "texte": "Gare routière"})
                c = self.suivre(*reponses)
                self.assertEqual((c["etape_id"], c["fin"], c["situation"]), ("fin.suspendu", True, "hors_perimetre"))
                self.assertEqual(c["consigne"], parcours.TEXTE_SUSPENDU)
                self.assertEqual(self.bilan()["localisation"], "Repère : Gare routière")


class TestSituationsSansFicheClassees(BaseApi):
    """Parcours fictif : aucune fiche pour ces situations, donc repli prudent sans triage."""

    def test_repli_prudent_sans_triage(self):
        for situation in ("etouffement", "hemorragie", "brulure", "avc"):
            with self.subTest(situation=situation):
                self.classement.return_value = Classement(situation=situation)
                self.session()
                c = self.message("Texte fictif").json()
                self.assertEqual((c["etape_id"], c["repli"], c["fin"], c["situation"]),
                                 ("fin.repli", True, True, situation))


class TestHorsPerimetre(BaseApi):
    situation_classee = "hors_perimetre"

    def test_guidage_suspendu_alerte_et_position_maintenues(self):
        self.session()
        c = self.message(position={"type": "gps", "lat": 35.7, "lon": -5.8, "precision_m": 10}).json()
        self.assertEqual((c["etape_id"], c["fin"]), ("fin.suspendu", True))
        self.assertIn("141", c["consigne"])
        self.assertTrue(self.bilan()["localisation"].startswith("GPS"))


# --------------------------------------------------------------------------- #
# S2-C3 : langues
# --------------------------------------------------------------------------- #

class TestLangues(BaseApi):
    def test_changer_de_langue_garde_letape(self):
        r = self.client.post("/api/session", json={"langue": "ar"})
        self.assertEqual(r.json()["langue"], "ar")
        self.message()
        self.suivre("non")
        for langue in ("ary", "fr", "ar"):
            etat = self.client.post("/api/langue", json={"langue": langue}).json()
            self.assertEqual((etat["langue"], etat["etape"]["etape_id"]), (langue, "triage.respire_t_il"))
            self.assertEqual(etat["etape"]["langue_consigne"], "fr")  # aucune traduction relue

    def test_langue_inconnue(self):
        self.session()
        r = self.client.post("/api/langue", json={"langue": "en"})
        self.assertEqual((r.status_code, self.code(r)), (422, "langue_invalide"))
        self.assertEqual(self.client.post("/api/session", json={"langue": "xx"}).json()["langue"], "fr")

    def test_traduction_relue_utilisee_sinon_francais(self):
        etape = Etape("inconscience.etape_2", question="continuer", texte="[TEST] fr",
                      textes={"ar": "[TEST] ar"})
        for langue, attendu in (("ar", ("[TEST] ar", "ar")), ("ary", ("[TEST] fr", "fr")), ("fr", ("[TEST] fr", "fr"))):
            etat = parcours.EtatSession(expire_le=parcours.maintenant(), langue=langue, etape=etape)
            c = parcours._consigne(etat)
            self.assertEqual((c.consigne, c.langue_consigne), attendu)

    @AVEC_WEB
    def test_fichier_de_traductions_complet(self):
        source = (RACINE / "web" / "i18n.js").read_text(encoding="utf-8")
        traductions = json.loads(source[source.index("{"): source.rindex("}") + 1])
        self.assertEqual(set(traductions), {"fr", "ar", "ary"})
        cles = set(traductions["fr"])
        for langue in ("ar", "ary"):
            self.assertEqual(set(traductions[langue]), cles, langue)
            self.assertEqual(traductions[langue]["_dir"], "rtl")
        for b in BOUTONS_CONTRAT:
            self.assertIn(f"bouton_{b}", cles)
        fr = traductions["fr"]
        for code, texte in parcours.QUESTIONS.items():
            self.assertEqual(fr[f"q_{code}"], texte)  # mêmes textes que le serveur
        self.assertEqual(fr["texte_repli"], parcours.TEXTE_REPLI)
        self.assertEqual(fr["texte_indisponible"], parcours.TEXTE_INDISPONIBLE)
        self.assertEqual(fr["texte_suspendu"], parcours.TEXTE_SUSPENDU)
        for langue in ("ar", "ary"):
            for cle in [c for c in cles if c.startswith(("q_", "texte_"))]:
                self.assertTrue(traductions[langue][cle].startswith("[TEST]"), (langue, cle))

    @AVEC_WEB
    def test_aucun_texte_code_en_dur(self):
        """Tout texte visible passe par i18n.js, sauf les numéros et le nom de chaque langue."""
        from html.parser import HTMLParser

        class Lecteur(HTMLParser):
            def __init__(self):
                super().__init__()
                self.pile, self.trous = [], []

            def handle_starttag(self, tag, attrs):
                self.pile.append((tag, dict(attrs)))

            def handle_endtag(self, tag):
                while self.pile and self.pile.pop()[0] != tag:
                    pass

            def handle_data(self, texte):
                tag, attrs = self.pile[-1] if self.pile else ("", {})
                if texte.strip() and tag not in ("script", "style") and "data-i18n" not in attrs \
                        and "data-langue" not in attrs and not texte.strip().isdigit():
                    self.trous.append(texte.strip())
                for attr in ("placeholder", "aria-label"):
                    if attr in attrs and f"data-i18n-{'aria' if attr == 'aria-label' else attr}" not in attrs:
                        self.trous.append(f"{tag}[{attr}]")

        lecteur = Lecteur()
        lecteur.feed((RACINE / "web" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(lecteur.trous, [])

        import re
        source = (RACINE / "web" / "i18n.js").read_text(encoding="utf-8")
        cles = set(json.loads(source[source.index("{"): source.rindex("}") + 1])["fr"])
        app = (RACINE / "web" / "app.js").read_text(encoding="utf-8")
        utilisees = set(re.findall(r'\bt\("([a-z_0-9]+)"', app))
        prefixes = {u for u in utilisees if u.endswith("_")}  # t("bouton_" + id), t("q_" + code)…
        self.assertTrue(all(any(c.startswith(p) for c in cles) for p in prefixes))
        utilisees -= prefixes
        utilisees |= set(re.findall(r'"([a-z]+_[a-z_]+)"', app)) & {c for c in cles}  # clés passées en variable
        self.assertTrue(utilisees)
        self.assertEqual(utilisees - cles, set())


# --------------------------------------------------------------------------- #
# S2-C5 : jeton anonyme, reprise, effacement
# --------------------------------------------------------------------------- #

class TestSessionSecurisee(BaseApi):
    def test_cookie_httponly_samesite_strict(self):
        r = self.client.post("/api/session", json={"langue": "fr"})
        cookie = r.headers["set-cookie"].lower()
        for attendu in (f"{parcours.COOKIE}=", "httponly", "samesite=strict", "path=/api", "max-age=3600"):
            self.assertIn(attendu, cookie)
        self.assertNotIn("secure", cookie)  # HTTP local
        r = self.client.post("/api/session", headers={"X-Forwarded-Proto": "https"})
        self.assertIn("secure", r.headers["set-cookie"].lower())

    def test_jeton_est_un_jwt_hs256(self):
        self.session()
        jeton = self.client.cookies[parcours.COOKIE]
        entete, corps, _ = jeton.split(".")
        self.assertEqual(json.loads(parcours._deb64(entete)), {"alg": "HS256", "typ": "JWT"})
        self.assertEqual(set(json.loads(parcours._deb64(corps))), {"sid", "iat", "exp"})

    def test_sans_jeton_valide_401(self):
        requetes = (
            ("POST", "/api/message", {"texte": "Au secours"}),
            ("POST", "/api/reponse", {"etape_id": "triage.repond_il", "reponse": "oui"}),
            ("GET", "/api/bilan", None),
            ("GET", "/api/etape", None),
            ("POST", "/api/langue", {"langue": "ar"}),
        )
        sid = self.session()
        vrai = self.client.cookies[parcours.COOKIE]
        entete, corps, signature = vrai.split(".")
        faux_corps = parcours._b64(json.dumps({"sid": sid, "iat": 0, "exp": 9999999999}).encode())
        aucun_alg = parcours._b64(b'{"alg":"none","typ":"JWT"}')
        signature_alteree = ("A" if signature[0] != "A" else "B") + signature[1:]  # 6 bits pleins modifiés
        jetons = (None, "abc", f"{entete}.{faux_corps}.{signature}", f"{aucun_alg}.{corps}.",
                  f"{entete}.{corps}.{signature_alteree}")
        for jeton in jetons:
            client = TestClient(app)
            if jeton:
                client.cookies.set(parcours.COOKIE, jeton, path="/api")
            for methode, chemin, corps_json in requetes:
                with self.subTest(jeton=jeton, chemin=chemin):
                    r = client.request(methode, chemin, json=corps_json)
                    self.assertEqual(r.status_code, 401)
                    self.assertEqual(r.json(), {"erreur": {"code": "non_autorise", "message": r.json()["erreur"]["message"]}})

    def test_identifiant_dune_autre_session_refuse(self):
        self.session()
        r = self.message(session_id="autre-session")
        self.assertEqual((r.status_code, self.code(r)), (401, "non_autorise"))

    def test_session_expiree(self):
        self.session()
        plus_tard = parcours.maintenant() + timedelta(hours=1, seconds=1)
        with patch.object(parcours, "maintenant", lambda: plus_tard):
            r = self.message()
        self.assertEqual((r.status_code, self.code(r)), (401, "session_expiree"))

    def test_session_inconnue_apres_redemarrage(self):
        self.session()
        parcours.SESSIONS.clear()
        r = self.message()
        self.assertEqual((r.status_code, self.code(r)), (401, "session_inconnue"))

    def test_expiration_dans_une_heure(self):
        r = self.client.post("/api/session", json={"langue": "fr"})
        expire = datetime.fromisoformat(r.json()["expire_le"])
        self.assertLessEqual(expire - parcours.maintenant(), timedelta(hours=1))
        self.assertGreater(expire - parcours.maintenant(), timedelta(minutes=59))

    def test_reprise_apres_rechargement(self):
        self.session()
        self.message()
        self.suivre("non", "oui")
        jeton = self.client.cookies[parcours.COOKIE]
        nouvel_onglet = TestClient(app)  # même cookie, page rechargée
        nouvel_onglet.cookies.set(parcours.COOKIE, jeton, path="/api")
        etat = nouvel_onglet.get("/api/etape").json()
        self.assertEqual(etat["etape"]["etape_id"], "inconscience.etape_1")
        r = nouvel_onglet.post("/api/reponse", json={"etape_id": "inconscience.etape_1", "reponse": "oui"})
        self.assertEqual(r.json()["etape_id"], "inconscience.etape_2")

    def test_reprise_avant_tout_message(self):
        self.session()
        self.assertIsNone(self.client.get("/api/etape").json()["etape"])

    def test_position_et_bilan_effaces_a_la_fin_de_la_session(self):
        sid = self.session()
        self.message(position={"type": "repere", "texte": "Marché"})
        plus_tard = parcours.maintenant() + timedelta(hours=1)
        with patch.object(parcours, "maintenant", lambda: plus_tard):
            parcours._purger()
        self.assertNotIn(sid, parcours.SESSIONS)


class TestPurgePeriodique(unittest.IsolatedAsyncioTestCase):
    async def test_purge_sans_aucune_requete(self):
        parcours.SESSIONS.clear()
        parcours.SESSIONS["ancienne"] = parcours.EtatSession(expire_le=parcours.maintenant() - timedelta(seconds=1))
        parcours.SESSIONS["active"] = parcours.EtatSession(expire_le=parcours.maintenant() + timedelta(hours=1))
        with patch.object(parcours, "INTERVALLE_PURGE", 0.01):
            async with parcours._cycle(None):
                await asyncio.sleep(0.05)
        self.assertEqual(set(parcours.SESSIONS), {"active"})
        parcours.SESSIONS.clear()

    def test_purge_lancee_au_demarrage_de_lapi(self):
        """Le cycle de vie du routeur est fusionné avec celui du lot A dans api.main."""
        purge = AsyncMock()
        with patch("api.main.classer", AsyncMock()), patch("api.main.indexer", AsyncMock()), \
                patch("api.main.ingest_all_protocols", AsyncMock()), \
                patch.object(parcours, "_purge_periodique", purge):
            with TestClient(app):
                pass
        purge.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
