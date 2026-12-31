import asyncio
import csv
import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from api.classification import Message, ModeleIndisponible, classer
from api.confidentialite import masquer
from api.indices import indice
from api.recherche import BASE, CORPUS, DIMENSION, indexer, rechercher, sparse


def donnees_fictives():
    with Path(__file__).with_name("confidentialite.csv").open(encoding="utf8") as f:
        cas = list(csv.DictReader(f))
    assert len(cas) == 30
    return cas


@pytest.mark.parametrize("cas", donnees_fictives(), ids=lambda c: str(len(c["texte"])))
def test_presidio(cas):
    remplace = masquer(cas["texte"])
    assert cas["nom"] not in remplace and cas["numero"] not in remplace
    assert "[nom]" in remplace and "[numéro]" in remplace


def test_donnees_masquees_avant_les_deux_modeles():
    async def essai():
        exemple = donnees_fictives()[0]
        with patch("api.classification.rechercher", return_value=CORPUS[:3]) as recherche:
            with patch.object(httpx.AsyncClient, "post", side_effect=httpx.ConnectError("test")) as envoi:
                with pytest.raises(ModeleIndisponible):
                    await classer(Message(texte=exemple["texte"]))
                for texte in (recherche.await_args.args[1], str(envoi.await_args.kwargs["json"])):
                    assert exemple["nom"] not in texte and exemple["numero"] not in texte
                    assert "[nom]" in texte
    asyncio.run(essai())


@pytest.mark.parametrize("phrase", [
    "Aidez-moi vite !!!", "Il y a quelqu'un par terre.",
    "Je ne sais pas si elle dort ou si elle a perdu connaissance.",
])
def test_ambigu_meme_si_qwen_hesite(phrase):
    async def essai():
        reponse = httpx.Response(200, request=httpx.Request("POST", "http://ollama/api/chat"), json={
            "done": True, "done_reason": "stop", "message": {
                "role": "assistant", "content": '{"situation":"inconscience"}',
            },
        })
        with patch("api.classification.rechercher", return_value=CORPUS[:3]):
            with patch.object(httpx.AsyncClient, "post", return_value=reponse):
                assert (await classer(Message(texte=phrase))).situation == "ambigu"
    asyncio.run(essai())


def test_negations():
    assert masquer("Un AVC suspecté") == "Un AVC suspecté"
    assert indice("Il ne répond pas mais il respire") == "inconscience"
    assert indice("Il ne répond pas et ne respire plus") == "arret_cardiaque"
    assert indice("ما كيتحركش وما كيتنفسش") == "arret_cardiaque"
    assert indice("فاقد الوعي ولكنه يتنفس") == "inconscience"
    assert indice("Ce n'est pas un AVC") == "ambigu"


def test_hybride_sans_aucun_reseau():
    def repondre(r):
        if r.url.path == "/api/embed":
            corps = json.loads(r.content)
            assert corps["model"] == "bge-m3"
            return httpx.Response(200, json={"embeddings": [[0.1] * DIMENSION]})
        assert str(r.url) == BASE + "/points/query"
        corps = json.loads(r.content)
        assert corps["query"] == {"fusion": "rrf"}
        dense, creux = corps["prefetch"]
        assert dense["using"] == "bge" and len(dense["query"]) == 1024
        assert creux["using"] == "mots" and creux["query"] == sparse("Il respire")
        return httpx.Response(200, json={"result": {"points": [{"id": 0, "payload": CORPUS[0]}]}})

    async def essai():
        async with httpx.AsyncClient(transport=httpx.MockTransport(repondre)) as client:
            assert await rechercher(client, "Il respire") == [CORPUS[0]]
    asyncio.run(essai())


def test_indexation_rejouable_et_separee_des_fiches():
    def repondre(r):
        assert str(r.url).startswith(BASE) and "protocoles" not in str(r.url)
        if r.method == "GET":
            return httpx.Response(200)
        assert r.url.path.endswith("/points/count")
        return httpx.Response(200, json={"result": {"count": len(CORPUS)}})

    async def essai():
        async with httpx.AsyncClient(transport=httpx.MockTransport(repondre)) as client:
            await indexer(client)
    asyncio.run(essai())
