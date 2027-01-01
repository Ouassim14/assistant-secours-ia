"""Arbre LangGraph déterministe basé exclusivement sur les réponses du témoin."""

from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from api.graph.retrieval import get_protocol_step
from api.graph.schemas import (
    DecisionInput,
    DecisionResult,
    Language,
    ProtocolId,
    ProtocolStep,
    ProtocolTransition,
    Question,
    Situation,
    StepResponse,
)

FIRST_STEP_ID = "etape_1"
SAFETY = "Vérifie que tu peux intervenir sans danger pour toi ou les autres."


class _DecisionState(TypedDict, total=False):
    langue: Language
    repond_il: Literal["oui", "non", "incertain"] | None
    respire_t_il: Literal["oui", "non", "anormale", "incertain"] | None
    question: Question | None
    situation: Situation | None
    protocol_id: ProtocolId | None
    step_id: str | None
    step_response: StepResponse | None
    instruction: str | None


def _initial_route(state: _DecisionState) -> str:
    return "advance" if state.get("protocol_id") is not None else "presence"


def _route(state: _DecisionState) -> dict:
    return {}


def _presence(state: _DecisionState) -> dict:
    response = state.get("repond_il")
    if response is None:
        return {"question": "repond_il", "situation": None, "instruction": SAFETY}
    if response == "oui":
        if situation := state.get("situation"):
            return {"protocol_id": situation, "step_id": FIRST_STEP_ID}
        return {"question": None, "situation": "hors_perimetre"}
    return {"question": None, "situation": None}


def _respiration(state: _DecisionState) -> dict:
    response = state.get("respire_t_il")
    if response is None:
        return {
            "question": "respire_t_il",
            "instruction": (
                f"{SAFETY} Appelle immédiatement les secours en haut-parleur. "
                "Si la personne ne répond pas, vérifie si elle respire normalement "
                "pendant que l’appel aboutit. Des halètements ne sont pas normaux."
            ),
        }
    if response == "oui":
        return {
            "question": None,
            "situation": "inconscience",
            "protocol_id": "inconscience",
            "step_id": FIRST_STEP_ID,
        }
    return {
        "question": None,
        "situation": "arret_cardiaque",
        "protocol_id": "arret_cardiaque",
        "step_id": FIRST_STEP_ID,
    }


def _after_presence(state: _DecisionState) -> str:
    if state.get("protocol_id"):
        return "instruction"
    return "respiration" if state.get("repond_il") in ("non", "incertain") else "end"


def _after_respiration(state: _DecisionState) -> str:
    return "instruction" if state.get("protocol_id") is not None else "end"


async def _instruction(state: _DecisionState) -> dict:
    protocol_id = state.get("protocol_id")
    step_id = state.get("step_id")
    if protocol_id is None or step_id is None:
        raise RuntimeError("Le nœud de récupération exige un protocole et une étape.")
    step = await get_protocol_step(protocol_id, step_id)
    return {"instruction": step.instruction(state["langue"]), "question": step.question}


async def _advance(state: _DecisionState) -> dict:
    protocol_id = state.get("protocol_id")
    step_id = state.get("step_id")
    response = state.get("step_response")
    if protocol_id is None or step_id is None or response is None:
        raise RuntimeError("La progression exige un protocole, une étape et une réponse.")

    current_step = await get_protocol_step(protocol_id, step_id)
    # Une dégradation peut survenir avant l'étape de surveillance.
    if response == "inconscient" and protocol_id in (
        "avc", "brulure", "hemorragie", "etouffement",
    ):
        transition = ProtocolTransition(
            protocol_id="arret_cardiaque" if protocol_id == "etouffement" else "inconscience",
            step_id=FIRST_STEP_ID if protocol_id == "etouffement" else "etape_5",
        )
    elif response not in current_step.transitions:
        raise ValueError(
            f"La réponse '{response}' n'est pas prévue pour "
            f"{protocol_id}/{step_id}."
        )
    else:
        transition = current_step.transitions[response]
    target = transition.as_target()
    if target is None:
        return {
            "question": None,
            "situation": transition.situation,
            "protocol_id": None,
            "step_id": None,
            "instruction": None,
        }

    next_step: ProtocolStep = await get_protocol_step(
        target.protocol_id,
        target.step_id,
    )
    return {
        "question": next_step.question,
        "situation": target.protocol_id,
        "protocol_id": target.protocol_id,
        "step_id": target.step_id,
        "instruction": next_step.instruction(state["langue"]),
    }


_builder = StateGraph(_DecisionState)
_builder.add_node("route", _route)
_builder.add_node("presence", _presence)
_builder.add_node("respiration", _respiration)
_builder.add_node("instruction", _instruction)
_builder.add_node("advance", _advance)
_builder.add_edge(START, "route")
_builder.add_conditional_edges(
    "route",
    _initial_route,
    {"presence": "presence", "advance": "advance"},
)
_builder.add_conditional_edges(
    "presence",
    _after_presence,
    {"respiration": "respiration", "instruction": "instruction", "end": END},
)
_builder.add_conditional_edges(
    "respiration",
    _after_respiration,
    {"instruction": "instruction", "end": END},
)
_builder.add_edge("instruction", END)
_graph = _builder.compile()


async def decide(decision: DecisionInput | dict) -> DecisionResult:
    """Évaluer la même arborescence pour les mêmes réponses, sans appel au modèle."""
    validated = (
        decision
        if isinstance(decision, DecisionInput)
        else DecisionInput.model_validate(decision)
    )
    state = await _graph.ainvoke(validated.model_dump())
    return DecisionResult.model_validate(
        {
            "question": state.get("question"),
            "situation": state.get("situation"),
            "protocol_id": state.get("protocol_id"),
            "step_id": state.get("step_id"),
            "instruction": state.get("instruction"),
        }
    )
