import unittest
from datetime import date, timedelta
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from api.graph.routes import router
from api.graph.schemas import Translation, TranslationNotReviewed
from tests.test_graph import load_protocol_steps


class TestTranslations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.steps = load_protocol_steps()
        self.app = FastAPI()
        self.app.include_router(router)

    def test_all_steps_have_both_versions(self):
        self.assertEqual(len(self.steps), 36)
        for key, step in self.steps.items():
            with self.subTest(step=key):
                self.assertEqual(set(step.translations), {"ar", "darija"})
                self.assertNotIn("translations", step.model_dump())
                for language, version in step.translations.items():
                    self.assertRegex(version.text, r"[ء-ي]")
                    if not version.review.approved:
                        with self.assertRaises(TranslationNotReviewed):
                            step.instruction(language)

    async def test_api_blocks_unreviewed_versions_on_entry_and_progression(self):
        async def retrieve(protocol_id, step_id):
            return self.steps[protocol_id, step_id]

        first = self.steps["avc", "etape_1"]
        entry = {"repond_il": "oui", "situation": "avc"}
        transport = httpx.ASGITransport(app=self.app)
        with patch("api.graph.decision.get_protocol_step", side_effect=retrieve):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.post("/api/decision", json=entry)
                self.assertEqual(response.json()["instruction"], first.text)
                for name, day in (
                    (None, None), ("Test", None), (" ", date.today()),
                    (None, date.today()), ("Test", date.today() + timedelta(days=1)),
                ):
                    first.translations["ar"] = Translation(
                        text="مسودة", review={"reviewer": name, "date": day}
                    )
                    response = await client.post("/api/decision", json={**entry, "langue": "ar"})
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json(), {"detail": "traduction_non_relue"})

                first.translations["ar"] = Translation(
                    text="اختبار", review={"reviewer": "Test", "date": date.today()}
                )
                response = await client.post("/api/decision", json={**entry, "langue": "ar"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["instruction"], "اختبار")
                first.translations.pop("darija")
                response = await client.post("/api/decision", json={**entry, "langue": "darija"})
                self.assertEqual(response.status_code, 403)
                self.steps["avc", "etape_2"].translations.clear()
                response = await client.post("/api/decision", json={
                    "protocol_id": "avc", "step_id": "etape_1",
                    "step_response": "continuer", "langue": "ar",
                })
                self.assertEqual(response.status_code, 403)
