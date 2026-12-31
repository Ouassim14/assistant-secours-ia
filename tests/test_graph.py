import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from api.graph.decision import FIRST_STEP_ID, decide
from api.graph.schemas import ProtocolDocument, ProtocolStep, SourceCitation


PROTOCOL_DIRECTORY = Path(__file__).parents[1] / "data" / "protocoles"


def load_protocol_steps():
    steps = {}
    for protocol_id in ("inconscience", "arret_cardiaque"):
        data = json.loads(
            (PROTOCOL_DIRECTORY / f"{protocol_id}.json").read_text(encoding="utf-8")
        )
        protocol = ProtocolDocument.model_validate(data)
        steps.update(
            {(protocol_id, step.step_id): step for step in protocol.steps}
        )
    return steps


class TestDecisionGraph(unittest.IsolatedAsyncioTestCase):
    async def test_questions_and_branches_are_deterministic(self):
        instruction = "Texte fictif récupéré pour le test."
        cases = (
            ({}, {"question": "repond_il"}),
            ({"repond_il": "non"}, {"question": "respire_t_il"}),
            (
                {"repond_il": "non", "respire_t_il": "oui"},
                {
                    "situation": "inconscience",
                    "protocol_id": "inconscience",
                    "step_id": FIRST_STEP_ID,
                    "instruction": instruction,
                },
            ),
            (
                {"repond_il": "non", "respire_t_il": "non"},
                {
                    "situation": "arret_cardiaque",
                    "protocol_id": "arret_cardiaque",
                    "step_id": FIRST_STEP_ID,
                    "instruction": instruction,
                },
            ),
            (
                {"repond_il": "non", "respire_t_il": "anormale"},
                {
                    "situation": "arret_cardiaque",
                    "protocol_id": "arret_cardiaque",
                    "step_id": FIRST_STEP_ID,
                    "instruction": instruction,
                },
            ),
            (
                {"repond_il": "non", "respire_t_il": "incertain"},
                {"situation": "ambigu"},
            ),
            ({"repond_il": "incertain"}, {"situation": "ambigu"}),
            ({"repond_il": "oui"}, {"situation": "hors_perimetre"}),
        )

        fake_step = ProtocolStep(
            step_id=FIRST_STEP_ID,
            text=instruction,
            source=SourceCitation(organisme="Test", reference="Test"),
        )
        with patch(
            "api.graph.decision.get_protocol_step",
            new_callable=AsyncMock,
            return_value=fake_step,
        ) as retrieval:
            for answers, expected in cases:
                with self.subTest(answers=answers):
                    for _ in range(5):
                        result = await decide(answers)
                        self.assertEqual(
                            result.model_dump(exclude_none=True),
                            expected,
                        )
            self.assertEqual(retrieval.await_count, 15)

    async def test_complete_protocol_branches_repeat_identically_five_times(self):
        steps = load_protocol_steps()
        branches = (
            (
                "inconscience sans traumatisme puis respiration anormale",
                {"repond_il": "non", "respire_t_il": "oui"},
                [
                    ("traumatisme_possible", "non"),
                    ("continuer", "continuer"),
                    ("respire_t_il", "oui"),
                    ("respire_t_il", "anormale"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                ],
                [
                    ("inconscience", "etape_1"),
                    ("inconscience", "etape_2"),
                    ("inconscience", "etape_4"),
                    ("inconscience", "etape_4"),
                    ("arret_cardiaque", "etape_1"),
                    ("arret_cardiaque", "etape_2"),
                    ("arret_cardiaque", "etape_3"),
                    ("arret_cardiaque", "etape_4"),
                    ("arret_cardiaque", "etape_5"),
                ],
            ),
            (
                "inconscience avec traumatisme possible",
                {"repond_il": "non", "respire_t_il": "oui"},
                [
                    ("traumatisme_possible", "oui"),
                    ("continuer", "continuer"),
                    ("respire_t_il", "non"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                    ("continuer", "continuer"),
                ],
                [
                    ("inconscience", "etape_1"),
                    ("inconscience", "etape_3"),
                    ("inconscience", "etape_4"),
                    ("arret_cardiaque", "etape_1"),
                    ("arret_cardiaque", "etape_2"),
                    ("arret_cardiaque", "etape_3"),
                    ("arret_cardiaque", "etape_4"),
                    ("arret_cardiaque", "etape_5"),
                ],
            ),
            (
                "traumatisme incertain et respiration incertaine",
                {"repond_il": "non", "respire_t_il": "oui"},
                [
                    ("traumatisme_possible", "incertain"),
                    ("continuer", "continuer"),
                    ("respire_t_il", "incertain"),
                ],
                [
                    ("inconscience", "etape_1"),
                    ("inconscience", "etape_3"),
                    ("inconscience", "etape_4"),
                ],
            ),
            (
                "arrêt cardiaque après absence de respiration",
                {"repond_il": "non", "respire_t_il": "non"},
                [("continuer", "continuer")] * 4,
                [
                    ("arret_cardiaque", "etape_1"),
                    ("arret_cardiaque", "etape_2"),
                    ("arret_cardiaque", "etape_3"),
                    ("arret_cardiaque", "etape_4"),
                    ("arret_cardiaque", "etape_5"),
                ],
            ),
            (
                "arrêt cardiaque après respiration anormale",
                {"repond_il": "non", "respire_t_il": "anormale"},
                [("continuer", "continuer")] * 4,
                [
                    ("arret_cardiaque", "etape_1"),
                    ("arret_cardiaque", "etape_2"),
                    ("arret_cardiaque", "etape_3"),
                    ("arret_cardiaque", "etape_4"),
                    ("arret_cardiaque", "etape_5"),
                ],
            ),
        )

        async def retrieve(protocol_id, step_id):
            return steps[(protocol_id, step_id)]

        with patch(
            "api.graph.decision.get_protocol_step",
            new_callable=AsyncMock,
            side_effect=retrieve,
        ):
            for name, initial_answers, script, expected in branches:
                sequences = []
                with self.subTest(branch=name):
                    for _ in range(5):
                        result = await decide(initial_answers)
                        sequence = [(result.protocol_id, result.step_id)]
                        for question, response in script:
                            self.assertEqual(result.question, question)
                            result = await decide(
                                {
                                    "protocol_id": result.protocol_id,
                                    "step_id": result.step_id,
                                    "step_response": response,
                                }
                            )
                            if result.step_id is not None:
                                sequence.append((result.protocol_id, result.step_id))
                        self.assertIsNone(result.question)
                        sequences.append(sequence)

                self.assertEqual(sequences, [expected] * 5)

    async def test_rejects_answers_outside_the_closed_set(self):
        with self.assertRaises(ValidationError):
            await decide({"repond_il": "peut-etre"})

        with self.assertRaises(ValidationError):
            await decide({"repond_il": "non", "respire_t_il": "pas-sûr"})

        with self.assertRaises(ValidationError):
            await decide(
                {
                    "protocol_id": "inconscience",
                    "step_id": "etape_1",
                    "step_response": "peut-etre",
                }
            )
