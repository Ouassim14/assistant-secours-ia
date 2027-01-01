"""Tests de démarrage. QDRANT_TEST_URL doit viser une instance de test isolée."""

import asyncio
import os
import unittest
from unittest.mock import patch

import httpx

from api.graph.ingestion import load_protocols
from api.graph.retrieval import ProtocolStepNotFound, get_protocol_step
from api.main import app, demarrage, sante


class TestStartup(unittest.IsolatedAsyncioTestCase):
    async def test_outage_is_logged_and_retried(self):
        recovered = asyncio.Event()

        async def warmup(*args, **kwargs):
            recovered.set()

        with (
            patch("api.main.ingest_all_protocols", side_effect=[
                httpx.ConnectError("offline"), None, None,
            ]) as ingest,
            patch("api.main.indexer", side_effect=[httpx.ReadTimeout("offline"), None]),
            patch("api.main.classer", side_effect=warmup),
            patch("api.main.RETRY_SECONDS", 0.01),
            self.assertLogs("uvicorn.error", level="WARNING") as logs,
        ):
            async with demarrage(app):
                self.assertEqual((await sante()).status_code, 503)
                await asyncio.wait_for(recovered.wait(), timeout=5)
                self.assertTrue(app.state.initialise)
                self.assertEqual(ingest.await_count, 3)
            self.assertIn("Qdrant", logs.output[0])

    @unittest.skipUnless(os.getenv("QDRANT_TEST_URL"), "Qdrant de test non configuré")
    async def test_exact_lookup_after_two_starts(self):
        url = os.environ["QDRANT_TEST_URL"].rstrip("/")
        documents = load_protocols()
        self.assertEqual(len(documents), 6)
        with (
            patch("api.graph.ingestion.QDRANT_URL", url),
            patch("api.graph.retrieval.QDRANT_URL", url),
            patch("api.main.indexer"),
            patch("api.main.classer"),
        ):
            async with httpx.AsyncClient(trust_env=False) as client:
                for _ in range(2):
                    async with demarrage(app):
                        self.assertTrue(app.state.initialise)
                        count = 0
                        for doc in documents:
                            for expected in doc.steps:
                                step = await get_protocol_step(
                                    doc.protocol_id, expected.step_id, client=client
                                )
                                self.assertEqual(step.model_dump(), expected.model_dump())
                                self.assertEqual(step.translations, {
                                    key: value for key, value in expected.translations.items()
                                    if value.review.approved
                                })
                                count += 1
                        self.assertEqual(count, 36)
                        result = await client.post(
                            f"{url}/collections/protocoles/points/scroll",
                            json={"limit": 100, "with_payload": True, "with_vector": False},
                        )
                        points = result.raise_for_status().json()["result"]["points"]
                        self.assertEqual(len(points), count)
                        self.assertEqual(sum(len(p["payload"]["translations"]) for p in points), 72)
                        with self.assertRaises(ProtocolStepNotFound):
                            await get_protocol_step("avc", "etape_absente", client=client)
