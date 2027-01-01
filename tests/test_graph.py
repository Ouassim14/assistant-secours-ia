import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from api.graph.decision import FIRST_STEP_ID, SAFETY, decide
from api.graph.schemas import ProtocolDocument, ProtocolStep, SourceCitation


PROTOCOL_DIRECTORY = Path(__file__).parents[1] / "data" / "protocoles"


def load_protocol_steps():
    steps = {}
    for protocol_id in (
        "inconscience", "arret_cardiaque", "etouffement", "hemorragie", "brulure", "avc",
    ):
        data = json.loads(
            (PROTOCOL_DIRECTORY / f"{protocol_id}.json").read_text(encoding="utf-8")
        )
        protocol = ProtocolDocument.model_validate(data)
        steps.update(
            {(protocol_id, step.step_id): step for step in protocol.steps}
        )
    return steps


class TestDecisionGraph(unittest.IsolatedAsyncioTestCase):
    async def test_responsive_branches_and_all_transitions(self):
        steps = load_protocol_steps()

        cough = steps["etouffement", "etape_2"]
        cleared = cough.transitions["liberee"]
        self.assertIsNone(steps["etouffement", cleared.step_id].question)

        async def retrieve(protocol_id, step_id):
            return steps[protocol_id, step_id]

        with patch("api.graph.decision.get_protocol_step", side_effect=retrieve):
            for situation in ("etouffement", "hemorragie", "brulure", "avc"):
                result = await decide({"repond_il": "oui", "situation": situation})
                self.assertEqual((result.protocol_id, result.step_id), (situation, FIRST_STEP_ID))
                self.assertEqual(result.instruction, steps[situation, FIRST_STEP_ID].text)
                result = await decide({
                    "repond_il": "non", "respire_t_il": "non", "situation": situation,
                })
                self.assertEqual(result.protocol_id, "arret_cardiaque")

            for (protocol_id, step_id), step in steps.items():
                for response, target in step.transitions.items():
                    with self.subTest(protocol=protocol_id, step=step_id, response=response):
                        result = await decide({
                            "protocol_id": protocol_id, "step_id": step_id,
                            "step_response": response,
                        })
                        self.assertEqual(result.situation, target.protocol_id or target.situation)
                        self.assertEqual(result.protocol_id, target.protocol_id)
                        self.assertEqual(result.step_id, target.step_id)
                        if target.protocol_id:
                            expected = steps[target.protocol_id, target.step_id]
                            self.assertEqual(result.instruction, expected.text)

    async def test_questions_and_branches_are_deterministic(self):
        instruction = "Texte fictif récupéré pour le test."
        cases = (
            ({}, {"question": "repond_il", "instruction": SAFETY}),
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
                {
                    "situation": "arret_cardiaque", "protocol_id": "arret_cardiaque",
                    "step_id": FIRST_STEP_ID, "instruction": instruction,
                },
            ),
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
            self.assertEqual(retrieval.await_count, 20)

    async def test_early_alert_and_deterioration(self):
        for response in ("non", "incertain"):
            result = await decide({"repond_il": response})
            self.assertEqual(result.question, "respire_t_il")
            self.assertIn("Appelle immédiatement", result.instruction)

        steps = load_protocol_steps()

        async def retrieve(protocol_id, step_id):
            return steps[protocol_id, step_id]

        with patch("api.graph.decision.get_protocol_step", side_effect=retrieve):
            for protocol in ("avc", "brulure", "hemorragie", "etouffement"):
                result = await decide({
                    "protocol_id": protocol, "step_id": FIRST_STEP_ID,
                    "step_response": "inconscient",
                })
                if protocol == "etouffement":
                    self.assertEqual(result.protocol_id, "arret_cardiaque")
                else:
                    self.assertEqual(result.question, "respire_t_il")
            for answer, expected in (("oui", "etape_9"), ("incertain", "etape_9"), ("non", "etape_4")):
                result = await decide({
                    "protocol_id": "etouffement", "step_id": "etape_8", "step_response": answer,
                })
                self.assertEqual(result.step_id, expected)
            for cause, expected in (("chimique", "etape_5"), ("electrique", "etape_6"), ("thermique", "etape_2")):
                result = await decide({
                    "protocol_id": "brulure", "step_id": FIRST_STEP_ID, "step_response": cause,
                })
                self.assertEqual(result.step_id, expected)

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
                ] + [("continuer", "continuer")] * 4,
                [
                    ("inconscience", "etape_1"),
                    ("inconscience", "etape_3"),
                    ("inconscience", "etape_4"),
                ] + [("arret_cardiaque", f"etape_{n}") for n in range(1, 6)],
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
