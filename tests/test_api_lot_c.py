"""Tests de l'API du parcours (lot C). Textes fictifs, aucun appel réseau."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from api import parcours
from api.classification import Classement, ModeleIndisponible, SortieInvalide
from api.main import app

CHAMPS_BILAN = {"conscience", "respiration", "mecanisme", "localisation", "situation"}


@pytest.fixture(autouse=True)
def classement(monkeypatch):
    """Classement simulé ; on ne lance pas le lifespan (pas d'Ollama)."""
    simule = AsyncMock(return_value=Classement(situation="inconscience"))
    monkeypatch.setattr(parcours, "classer", simule)
    parcours.SESSIONS.clear()
    yield simule
    parcours.SESSIONS.clear()


@pytest.fixture
def client():
    return TestClient(app)  # sans « with » : le démarrage du lot A n'est pas exécuté


def nouvelle_session(client) -> str:
    r = client.post("/api/session", json={"langue": "fr"})
    assert r.status_code == 200
    assert set(r.json()) == {"session_id", "expire_le"}
    return r.json()["session_id"]


def message(client, sid, texte="Une personne est au sol", **extra):
    return client.post("/api/message", json={"session_id": sid, "texte": texte, **extra})


def reponse(client, sid, etape_id, rep, **extra):
    return client.post("/api/reponse", json={"session_id": sid, "etape_id": etape_id, "reponse": rep, **extra})


def code_erreur(r):
    return r.json()["erreur"]["code"]


def verifier_consigne(c):
    assert set(c) == {"etape_id", "situation", "consigne", "boutons", "source", "fin"}
    assert c["consigne"].startswith("[TEST]")
    assert set(c["source"]) == {"organisme", "reference"}
    for b in c["boutons"]:
        assert set(b) == {"id", "libelle"}
        assert b["id"] in {"oui", "non", "ne_sait_pas", "fait"}


def test_session_expire_dans_une_heure(client):
    r = client.post("/api/session", json={"langue": "fr"})
    sid = r.json()["session_id"]
    from datetime import datetime
    expire = datetime.fromisoformat(r.json()["expire_le"])
    assert expire.tzinfo is not None
    assert timedelta(minutes=59) < expire - parcours.maintenant() <= timedelta(hours=1)
    assert sid in parcours.SESSIONS


def test_parcours_complet_jusquau_bilan(client, classement):
    sid = nouvelle_session(client)
    gps = {"type": "gps", "lat": 35.7595, "lon": -5.834, "precision_m": 25}

    c = message(client, sid, position=gps).json()
    verifier_consigne(c)
    assert (c["etape_id"], c["situation"], c["fin"]) == ("alerte.appel", "inconscience", False)
    assert [b["id"] for b in c["boutons"]] == ["fait"]
    classement.assert_awaited_once()

    etapes = [
        ("alerte.appel", "fait", "inconscience.conscience"),
        ("inconscience.conscience", "non", "inconscience.respiration"),
        ("inconscience.respiration", "non", "arret.protocole"),
        ("arret.protocole", "fait", "fin.bilan"),
    ]
    for etape, rep, suivante in etapes:
        c = reponse(client, sid, etape, rep).json()
        verifier_consigne(c)
        assert c["etape_id"] == suivante

    assert c["fin"] is True and c["boutons"] == []
    assert c["situation"] == "arret_cardiaque"

    bilan = client.get("/api/bilan", params={"session_id": sid}).json()
    assert bilan == {
        "conscience": "non",
        "respiration": "non",
        "mecanisme": "non renseigné",
        "localisation": "GPS 35.75950, -5.83400 (précision ± 25 m)",
        "situation": "arret_cardiaque",
    }


def test_respiration_oui_mene_au_protocole_inconscience(client):
    sid = nouvelle_session(client)
    message(client, sid)
    reponse(client, sid, "alerte.appel", "fait")
    reponse(client, sid, "inconscience.conscience", "ne_sait_pas")
    c = reponse(client, sid, "inconscience.respiration", "oui").json()
    assert (c["etape_id"], c["situation"]) == ("inconscience.protocole", "inconscience")
    bilan = client.get("/api/bilan", params={"session_id": sid}).json()
    assert bilan["conscience"] == "ne sait pas"
    assert bilan["respiration"] == "oui"


def test_double_clic_ne_fait_pas_avancer(client):
    sid = nouvelle_session(client)
    message(client, sid)
    premier = reponse(client, sid, "alerte.appel", "fait")
    second = reponse(client, sid, "alerte.appel", "fait")
    assert premier.status_code == second.status_code == 200
    assert premier.json() == second.json()
    assert second.json()["etape_id"] == "inconscience.conscience"
    assert parcours.SESSIONS[sid].etape_id == "inconscience.conscience"


def test_second_message_ne_fait_pas_avancer(client, classement):
    sid = nouvelle_session(client)
    message(client, sid)
    reponse(client, sid, "alerte.appel", "fait")
    c = message(client, sid, "Il ne bouge toujours pas").json()
    assert c["etape_id"] == "inconscience.conscience"
    classement.assert_awaited_once()


@pytest.mark.parametrize("rep", ["Oui", "C'est fait", "oui", "inconnu"])
def test_reponse_invalide(client, rep):
    sid = nouvelle_session(client)
    message(client, sid)
    r = reponse(client, sid, "alerte.appel", rep)  # seul « fait » est accepté ici
    assert r.status_code == 422
    assert code_erreur(r) == "reponse_invalide"
    assert parcours.SESSIONS[sid].etape_id == "alerte.appel"


def test_reponse_mal_formee(client):
    sid = nouvelle_session(client)
    message(client, sid)
    r = client.post("/api/reponse", json={"session_id": sid, "etape_id": "alerte.appel"})
    assert r.status_code == 422 and code_erreur(r) == "reponse_invalide"


def test_session_inconnue(client):
    for r in (
        message(client, "inexistante"),
        reponse(client, "inexistante", "alerte.appel", "fait"),
        client.get("/api/bilan", params={"session_id": "inexistante"}),
        client.get("/api/bilan"),
        client.post("/api/message", json={"texte": "Au secours"}),
    ):
        assert r.status_code == 404
        assert code_erreur(r) == "session_inconnue"
        assert set(r.json()["erreur"]) == {"code", "message"}


def test_session_expiree(client, monkeypatch):
    sid = nouvelle_session(client)
    plus_tard = parcours.maintenant() + timedelta(hours=1, seconds=1)
    monkeypatch.setattr(parcours, "maintenant", lambda: plus_tard)
    r = message(client, sid)
    assert r.status_code == 410 and code_erreur(r) == "session_expiree"


def test_pas_de_message(client):
    sid = nouvelle_session(client)
    for texte in ("", "   "):
        r = message(client, sid, texte)
        assert r.status_code == 422 and code_erreur(r) == "pas_de_message"
    r = reponse(client, sid, "alerte.appel", "fait")
    assert r.status_code == 409 and code_erreur(r) == "pas_de_message"


def test_bilan_non_renseigne(client):
    sid = nouvelle_session(client)
    bilan = client.get("/api/bilan", params={"session_id": sid}).json()
    assert bilan == {champ: "non renseigné" for champ in CHAMPS_BILAN}


def test_position_repere_arrivee_apres_le_message(client):
    sid = nouvelle_session(client)
    message(client, sid)
    assert client.get("/api/bilan", params={"session_id": sid}).json()["localisation"] == "non renseigné"
    repere = {"type": "repere", "texte": "Devant la pharmacie"}
    c = reponse(client, sid, "alerte.appel", "fait", position=repere)
    assert c.status_code == 200
    bilan = client.get("/api/bilan", params={"session_id": sid}).json()
    assert bilan["localisation"] == "Repère : Devant la pharmacie"


def test_position_transmise_pendant_un_double_clic(client):
    sid = nouvelle_session(client)
    message(client, sid)
    reponse(client, sid, "alerte.appel", "fait")
    repere = {"type": "repere", "texte": "Rond-point"}
    reponse(client, sid, "alerte.appel", "fait", position=repere)
    assert client.get("/api/bilan", params={"session_id": sid}).json()["localisation"] == "Repère : Rond-point"


def test_position_invalide_ignoree_sans_bloquer(client):
    sid = nouvelle_session(client)
    r = message(client, sid, position={"type": "gps", "lat": 999, "lon": 0, "precision_m": 5})
    assert r.status_code == 200
    assert r.json()["etape_id"] == "alerte.appel"
    assert client.get("/api/bilan", params={"session_id": sid}).json()["localisation"] == "non renseigné"


@pytest.mark.parametrize("panne", [ModeleIndisponible(), SortieInvalide(), RuntimeError("imprévu")])
def test_repli_si_la_classification_echoue(client, classement, panne):
    classement.side_effect = panne
    sid = nouvelle_session(client)
    r = message(client, sid, "Il est tombé")
    assert r.status_code == 200
    assert (r.json()["etape_id"], r.json()["situation"]) == ("alerte.appel", "inconscience")
    classement.assert_awaited_once()


def test_situation_issue_de_la_classification(client, classement):
    classement.return_value = Classement(situation="arret_cardiaque")
    sid = nouvelle_session(client)
    assert message(client, sid).json()["situation"] == "arret_cardiaque"
    assert client.get("/api/bilan", params={"session_id": sid}).json()["situation"] == "arret_cardiaque"


def test_aucun_texte_libre_conserve(client):
    sid = nouvelle_session(client)
    message(client, sid, "Texte privé du témoin")
    assert "Texte privé" not in repr(parcours.SESSIONS[sid])


def test_route_classer_du_lot_a_inchangee(client):
    r = client.post("/classer", json={})
    assert r.status_code == 422 and code_erreur(r) == "message_invalide"


def test_parcours_fictif_coherent():
    p = parcours.ParcoursFictif()
    for etape_id, (texte, boutons) in p.etapes.items():
        assert texte.startswith("[TEST]")
        for suivante, _, _ in boutons.values():
            assert suivante in p.etapes
