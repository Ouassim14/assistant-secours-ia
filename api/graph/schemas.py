"""Contrats des fiches de protocole et de l'arbre de décision."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ProtocolId = Literal["inconscience", "arret_cardiaque"]
ProtocolStatus = Literal["a_relire", "valide"]
Population = Literal["adultes"]
PresenceResponse = Literal["oui", "non", "incertain"]
BreathingResponse = Literal["oui", "non", "anormale", "incertain"]
Situation = Literal[
    "inconscience",
    "arret_cardiaque",
    "ambigu",
    "hors_perimetre",
]
Question = Literal["repond_il", "respire_t_il"]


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


class ProtocolStep(StrictModel):
    step_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    text: str = Field(min_length=1)
    source: SourceCitation

    @field_validator("text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Le texte d'une étape ne peut pas être vide.")
        return value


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
        if (self.status == "valide") != (self.validation is not None):
            raise ValueError("Une fiche validée doit avoir une validation traçable.")
        return self


class DecisionInput(StrictModel):
    repond_il: PresenceResponse | None = None
    respire_t_il: BreathingResponse | None = None


class DecisionResult(StrictModel):
    question: Question | None = None
    situation: Situation | None = None
    protocol_id: ProtocolId | None = None
    step_id: str | None = None
    instruction: str | None = None