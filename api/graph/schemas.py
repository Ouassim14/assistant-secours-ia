"""Contrats des fiches de protocole et de l'arbre de décision."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ProtocolId = Literal["inconscience", "arret_cardiaque"]
ProtocolStatus = Literal["a_relire", "valide"]
Population = Literal["adultes"]
PresenceResponse = Literal["oui", "non", "incertain"]
BreathingResponse = Literal["oui", "non", "anormale", "incertain"]
StepQuestion = Literal["continuer", "traumatisme_possible", "respire_t_il"]
StepResponse = Literal["continuer", "oui", "non", "anormale", "incertain"]
Situation = Literal[
    "inconscience",
    "arret_cardiaque",
    "ambigu",
    "hors_perimetre",
]
Question = Literal[
    "repond_il",
    "respire_t_il",
    "continuer",
    "traumatisme_possible",
]

_RESPONSES_BY_QUESTION = {
    "continuer": {"continuer"},
    "traumatisme_possible": {"oui", "non", "incertain"},
    "respire_t_il": {"oui", "non", "anormale", "incertain"},
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceCitation(StrictModel):
    organisme: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    url: str | None = None

    @field_validator("organisme", "reference")
    @classmethod
    def reject_blank_citation(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("La citation de source ne peut pas être vide.")
        return value


class ProtocolApproval(StrictModel):
    reviewer: str = Field(min_length=1)
    validated_at: datetime

    @field_validator("reviewer")
    @classmethod
    def reject_blank_reviewer(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Le relecteur ne peut pas être vide.")
        return value


class ProtocolStepTarget(StrictModel):
    protocol_id: ProtocolId
    step_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")


class ProtocolTransition(StrictModel):
    protocol_id: ProtocolId | None = None
    step_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    situation: Situation | None = None

    @model_validator(mode="after")
    def validate_target(self):
        has_protocol = self.protocol_id is not None
        has_step = self.step_id is not None
        has_situation = self.situation is not None
        if has_protocol != has_step or has_protocol == has_situation:
            raise ValueError(
                "Une transition doit viser un protocole et une étape, ou une situation terminale."
            )
        return self

    def as_target(self) -> ProtocolStepTarget | None:
        if self.protocol_id is None or self.step_id is None:
            return None
        return ProtocolStepTarget(
            protocol_id=self.protocol_id,
            step_id=self.step_id,
        )


class ProtocolStep(StrictModel):
    step_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    text: str = Field(min_length=1)
    source: SourceCitation
    question: StepQuestion | None = None
    transitions: dict[StepResponse, ProtocolTransition] = Field(default_factory=dict)

    @field_validator("text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Le texte d'une étape ne peut pas être vide.")
        return value

    @model_validator(mode="after")
    def validate_transitions(self):
        if self.question is None:
            if self.transitions:
                raise ValueError("Une étape sans question ne peut pas avoir de transitions.")
            return self
        expected_responses = _RESPONSES_BY_QUESTION[self.question]
        if set(self.transitions) != expected_responses:
            raise ValueError(
                f"La question '{self.question}' doit définir les réponses "
                f"{sorted(expected_responses)}."
            )
        return self


class ProtocolDocument(StrictModel):
    protocol_id: ProtocolId
    population: Population
    version: str = Field(min_length=1)
    status: ProtocolStatus
    validation: ProtocolApproval | None = None
    steps: list[ProtocolStep] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_document(self):
        step_ids = [step.step_id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("Les identifiants d'étape doivent être uniques.")
        if "etape_1" not in step_ids:
            raise ValueError("La fiche doit contenir l'étape d'entrée 'etape_1'.")
        for step in self.steps:
            for transition in step.transitions.values():
                if (
                    transition.protocol_id == self.protocol_id
                    and transition.step_id not in step_ids
                ):
                    raise ValueError(
                        f"Étape cible inconnue : {self.protocol_id}/{transition.step_id}."
                    )
        if (self.status == "valide") != (self.validation is not None):
            raise ValueError("Une fiche validée doit avoir une validation traçable.")
        return self


class DecisionInput(StrictModel):
    repond_il: PresenceResponse | None = None
    respire_t_il: BreathingResponse | None = None
    protocol_id: ProtocolId | None = None
    step_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    step_response: StepResponse | None = None

    @model_validator(mode="after")
    def validate_mode(self):
        has_progression_data = any(
            value is not None
            for value in (self.protocol_id, self.step_id, self.step_response)
        )
        if has_progression_data:
            if (
                self.protocol_id is None
                or self.step_id is None
                or self.step_response is None
            ):
                raise ValueError(
                    "La progression exige protocol_id, step_id et step_response."
                )
            if self.repond_il is not None or self.respire_t_il is not None:
                raise ValueError(
                    "Une entrée de progression ne peut pas contenir les réponses de triage."
                )
        elif self.step_id is not None or self.step_response is not None:
            raise ValueError("Les données d'étape exigent un protocol_id.")
        return self


class DecisionResult(StrictModel):
    question: Question | None = None
    situation: Situation | None = None
    protocol_id: ProtocolId | None = None
    step_id: str | None = None
    instruction: str | None = None