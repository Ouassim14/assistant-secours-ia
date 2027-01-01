import json
import unittest
from pathlib import Path

import httpx
from pydantic import ValidationError

from api.graph.ingestion import ingest_protocol
from api.graph.retrieval import (
    ProtocolNotValidated,
    ProtocolStepNotFound,
    get_protocol_step,
)
from api.graph.schemas import ProtocolDocument, ProtocolStep, SourceCitation, Translation


def fiche(status="valide"):
    return ProtocolDocument(
        protocol_id="inconscience",
        population="adultes",
        version="test",
        status=status,
        validation=(
            {"reviewer": "Secouriste fictif de test", "validated_at": "2026-01-01T10:00:00Z"}
            if status == "valide"
            else None
        ),
        steps=[
            ProtocolStep(
                step_id="etape_1",
                text="Texte fictif de test.\nConserver les espaces.",
                source=SourceCitation(
                    organisme="Source de test",
                    reference="Référence fictive, test unitaire",
                ),
                question="continuer",
                transitions={
                    "continuer": {
                        "protocol_id": "inconscience",
                        "step_id": "etape_1",
                    }
                },
            )
        ],
    )


class TestProtocolSchemas(unittest.TestCase):
    def test_protocols_are_valid_cited_and_approved(self):
        protocol_directory = Path(__file__).parents[1] / "data" / "protocoles"
        for protocol_id in (
            "inconscience", "arret_cardiaque", "etouffement", "hemorragie", "brulure", "avc",
        ):
            with self.subTest(protocol_id=protocol_id):
                path = protocol_directory / f"{protocol_id}.json"
                document = ProtocolDocument.model_validate_json(
                    path.read_text(encoding="utf-8")
                )
                self.assertEqual(document.protocol_id, protocol_id)
                self.assertEqual(document.population, "adultes")
                self.assertEqual(document.status, "valide")
                self.assertIsNotNone(document.validation)
                self.assertEqual(document.validation.reviewer, "Dr. Bennani")
                self.assertEqual(document.validation.validated_at.date().isoformat(), "2027-01-01")
                self.assertTrue(document.steps)
                for step in document.steps:
                    self.assertTrue(step.source.organisme)
                    self.assertIn("Guidelines 2025", step.source.reference)
                    self.assertRegex(step.source.reference, r"\bpp?\.\s*\d+")
                    self.assertTrue(step.source.url.endswith(".pdf"))

    def test_rejects_duplicate_step_ids(self):
        document = fiche().model_dump()
        document["steps"].append(document["steps"][0])
        with self.assertRaises(ValidationError):
            ProtocolDocument.model_validate(document)

    def test_rejects_unexpected_fields(self):
        step = ProtocolStep(
            step_id="etape_1",
            text="Texte",
            source=SourceCitation(organisme="Test", reference="Test"),
        ).model_dump()
        step["consigne_generee"] = "Interdit"
        with self.assertRaises(ValidationError):
            ProtocolStep.model_validate(step)


class TestProtocolStore(unittest.IsolatedAsyncioTestCase):
    async def test_ingestion_stores_exact_payload_and_fetch_returns_exact_text(self):
        stored_points = [
            {"payload": {"protocol_id": "inconscience", "step_id": "ancienne_etape"}}
        ]
        operations = []

        async def handler(request):
            if request.method == "GET":
                operations.append("get")
                return httpx.Response(404, request=request)
            if request.method == "PUT" and request.url.path.endswith("/collections/protocoles"):
                operations.append("create")
                return httpx.Response(200, request=request, json={"status": "ok"})
            if request.method == "POST" and request.url.path.endswith("/points/delete"):
                operations.append("delete")
                body = json.loads(request.content)
                self.assertEqual(
                    body["filter"]["must"],
                    [{"key": "protocol_id", "match": {"value": "inconscience"}}],
                )
                keep = body["filter"]["must_not"][0]["has_id"]
                stored_points[:] = [point for point in stored_points if point.get("id") in keep]
                return httpx.Response(200, request=request, json={"status": "ok"})
            if request.method == "PUT" and "/points" in request.url.path:
                operations.append("upsert")
                stored_points.extend(json.loads(request.content)["points"])
                return httpx.Response(200, request=request, json={"status": "ok"})
            if request.method == "POST" and request.url.path.endswith("/points/scroll"):
                operations.append("scroll")
                body = json.loads(request.content)
                self.assertEqual(
                    body["filter"]["must"],
                    [
                        {"key": "protocol_id", "match": {"value": "inconscience"}},
                        {"key": "step_id", "match": {"value": "etape_1"}},
                    ],
                )
                return httpx.Response(
                    200,
                    request=request,
                    json={"result": {"points": stored_points, "next_page_offset": None}},
                )
            self.fail(f"Requête Qdrant inattendue : {request.method} {request.url}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            document = fiche()
            document.steps[0].translations.update({
                "ar": Translation(text="اختبار", review={"reviewer": "Test", "date": "2025-01-01"}),
                "darija": Translation(text="مسودة", review={"reviewer": None, "date": None}),
            })
            await ingest_protocol(document, client=client)
            step = await get_protocol_step("inconscience", "etape_1", client=client)

        self.assertEqual(set(stored_points[0]["payload"]["translations"]), {"ar", "darija"})
        self.assertEqual(set(step.translations), {"ar"})
        self.assertEqual(step.instruction("ar"), "اختبار")
        from api.adaptateur import traductions_relues
        self.assertEqual(traductions_relues(step), {"ar": "اختبار"})
        document.steps[0].translations["darija"] = Translation(
            text="تجربة", review={"reviewer": "Test", "date": "2025-01-01"}
        )
        self.assertEqual(traductions_relues(document.steps[0])["ary"], "تجربة")

        self.assertEqual(step.text, "Texte fictif de test.\nConserver les espaces.")
        self.assertEqual(step.question, "continuer")
        self.assertEqual(
            step.transitions["continuer"].step_id,
            "etape_1",
        )
        self.assertEqual(stored_points[0]["payload"]["status"], "valide")
        self.assertEqual(
            stored_points[0]["payload"]["transitions"]["continuer"]["protocol_id"],
            "inconscience",
        )
        self.assertEqual(
            stored_points[0]["payload"]["validation"]["reviewer"],
            "Secouriste fictif de test",
        )
        self.assertEqual(stored_points[0]["payload"]["source"]["organisme"], "Source de test")
        self.assertEqual(stored_points[0]["vector"], [0.0])
        self.assertEqual(operations, ["get", "create", "upsert", "delete", "scroll"])

    async def test_draft_fiche_cannot_supply_an_instruction(self):
        async def handler(request):
            return httpx.Response(
                200,
                request=request,
                json={
                    "result": {
                        "points": [
                            {
                                "payload": {
                                    "status": "a_relire",
                                    "validation": None,
                                    "step_id": "etape_1",
                                    "text": "Brouillon de test",
                                    "source": {
                                        "organisme": "Source de test",
                                        "reference": "Référence de test",
                                    },
                                }
                            }
                        ]
                    }
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(ProtocolNotValidated):
                await get_protocol_step("inconscience", "etape_1", client=client)

    async def test_unknown_step_fails_explicitly(self):
        async def handler(request):
            return httpx.Response(
                200,
                request=request,
                json={"result": {"points": []}},
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(ProtocolStepNotFound):
                await get_protocol_step("inconscience", "absente", client=client)
