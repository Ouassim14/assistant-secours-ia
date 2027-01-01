"""Pont entre l'API du parcours (lot C) et l'arbre de décision du lot B (S2-C1).

Seule l'API appelle l'arbre. Le navigateur ne voit que des etape_id et des identifiants
de boutons ; protocol_id et step_id restent dans la session serveur (Etape.interne).
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from api.graph.schemas import Translation

# Bouton de l'API -> réponse attendue par l'arbre du lot B.
REPONSES_ARBRE = {
    "oui": "oui",
    "non": "non",
    "ne_sait_pas": "incertain",
    "anormale": "anormale",
    "fait": "continuer",
    # Fiches étouffement et brûlure (S2-B2)
    "liberee": "liberee",
    "persiste": "persiste",
    "inconscient": "inconscient",
    "thermique": "thermique",
    "chimique": "chimique",
    "electrique": "electrique",
}

# Question de l'arbre -> boutons proposés (et seuls acceptés).
BOUTONS_PAR_QUESTION: dict[str, tuple[str, ...]] = {
    "repond_il": ("oui", "non", "ne_sait_pas"),
    "respire_t_il": ("oui", "non", "anormale", "ne_sait_pas"),
    "traumatisme_possible": ("oui", "non", "ne_sait_pas"),
    "continuer": ("fait",),
    "repond_encore": ("oui", "non", "ne_sait_pas"),
    "toux_efficace": ("oui", "non", "ne_sait_pas"),
    "etat_obstruction": ("liberee", "persiste", "inconscient", "ne_sait_pas"),
    "grossesse_ou_abdomen_inaccessible": ("oui", "non", "ne_sait_pas"),
    "objet_plante": ("oui", "non", "ne_sait_pas"),
    "saignement_controle": ("oui", "non", "ne_sait_pas"),
    "cause_brulure": ("thermique", "chimique", "electrique", "ne_sait_pas"),
}

# Fiches où la personne peut encore répondre : l'arbre du lot B demande d'abord
# « répond-elle ? » ; oui -> la fiche, non ou incertain -> la respiration.
SITUATIONS_CONSCIENTES = ("etouffement", "hemorragie", "brulure", "avc")

SITUATIONS_TERMINALES = ("ambigu", "hors_perimetre")
LANGUES_TRADUITES = ("ar", "ary")


def _en_dict(valeur) -> Mapping:
    if isinstance(valeur, Mapping):
        return valeur
    return valeur.model_dump() if hasattr(valeur, "model_dump") else {}


def traductions_relues(fiche) -> dict[str, str]:
    """Traductions d'une étape de fiche, seulement si elles ont été relues.

    Format proposé au lot B (même vocabulaire que ProtocolApproval) :
        "translations": {"ar": {"text": "...", "review": {"reviewer": "...", "validated_at": "..."}}}
    Une traduction sans relecteur ni date est ignorée : la page affiche alors le français
    avec une mention. Le lot C ne traduit jamais une consigne lui-même.
    """
    textes = {}
    for langue, brute in _en_dict(getattr(fiche, "translations", None) or {}).items():
        # Les fiches du lot B utilisent « darija » et review.date.
        if isinstance(brute, Translation):
            if brute.review.approved and langue in ("ar", "darija"):
                textes["ary" if langue == "darija" else langue] = brute.text
            continue
        traduction = _en_dict(brute)
        revue = _en_dict(traduction.get("review") or {})
        texte = traduction.get("text")
        if (langue in LANGUES_TRADUITES and isinstance(texte, str) and texte.strip()
                and str(revue.get("reviewer") or "").strip() and revue.get("validated_at")):
            textes[langue] = texte
    return textes


class Source(BaseModel):
    organisme: str
    reference: str
    url: str | None = None


@dataclass(frozen=True)
class Etape:
    """Un écran du parcours. Le texte vient d'une fiche, jamais du modèle de langage."""

    etape_id: str
    question: str | None = None            # code de question (BOUTONS_PAR_QUESTION)
    texte: str | None = None               # texte de la fiche, en français
    textes: Mapping[str, str] = field(default_factory=dict)  # traductions relues, par langue
    source: Source | None = None
    situation: str | None = None
    terminale: str | None = None           # « ambigu » ou « hors_perimetre » : l'arbre rend la main
    interne: Mapping[str, Any] = field(default_factory=dict)  # état privé du parcours
    boutons: tuple[str, ...] | None = None  # sinon déduits de la question

    def ids_boutons(self) -> tuple[str, ...]:
        if self.boutons is not None:
            return self.boutons
        return BOUTONS_PAR_QUESTION.get(self.question, ()) if self.question else ()


class FicheIndisponible(Exception):
    """Fiche absente, non validée ou incohérente : aucune consigne ne peut être servie."""


class ServiceIndisponible(Exception):
    """Panne passagère (Qdrant, réseau) : on pourra réessayer."""


class Parcours(Protocol):
    async def trier(self) -> Etape: ...
    async def entrer(self, situation: str) -> Etape:
        """Entrer directement dans une fiche (situation choisie par le témoin)."""
    async def repondre(self, etape: Etape, reponse: str) -> Etape:
        """« reponse » a déjà été vérifiée contre etape.ids_boutons()."""


# --------------------------------------------------------------------------- #
# Arbre du lot B
# --------------------------------------------------------------------------- #

class ParcoursFiches:
    """Adaptateur vers api.graph.decision.decide et les fiches stockées dans Qdrant."""

    def __init__(
        self,
        decide: Callable[[dict], Awaitable[Any]] | None = None,
        obtenir_etape: Callable[[str, str], Awaitable[Any]] | None = None,
    ):
        if decide is None:
            from api.graph.decision import decide
        if obtenir_etape is None:
            from api.graph.retrieval import get_protocol_step as obtenir_etape
        self._decide = decide
        self._obtenir_etape = obtenir_etape

    async def trier(self) -> Etape:
        return await self._decider({})

    async def entrer(self, situation: str) -> Etape:
        if situation in SITUATIONS_CONSCIENTES:
            return await self._decider({"situation": situation})
        respiration = {"inconscience": "oui", "arret_cardiaque": "non"}.get(situation)
        if respiration is None:
            raise FicheIndisponible(situation)
        return await self._decider({"repond_il": "non", "respire_t_il": respiration})

    async def repondre(self, etape: Etape, reponse: str) -> Etape:
        code = REPONSES_ARBRE[reponse]
        if "protocol_id" in etape.interne:
            return await self._decider({
                "protocol_id": etape.interne["protocol_id"],
                "step_id": etape.interne["step_id"],
                "step_response": code,
            })
        triage = {**etape.interne.get("triage", {}), etape.question: code}
        return await self._decider(triage)

    async def _appeler(self, fonction, *args):
        from api.graph.retrieval import (
            DuplicateProtocolStep,
            ProtocolNotValidated,
            ProtocolStepNotFound,
        )
        try:
            return await fonction(*args)
        except (ProtocolNotValidated, ProtocolStepNotFound, DuplicateProtocolStep, ValueError) as exc:
            # ValueError couvre aussi les ValidationError : réponse ou fiche incohérente.
            raise FicheIndisponible(type(exc).__name__) from None
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:  # collection « protocoles » absente : fiches non chargées
                raise FicheIndisponible("collection absente") from None
            raise ServiceIndisponible(f"HTTP {exc.response.status_code}") from None
        except Exception as exc:
            raise ServiceIndisponible(type(exc).__name__) from None

    async def _decider(self, entree: dict) -> Etape:
        resultat = await self._appeler(self._decide, entree)

        if resultat.protocol_id and resultat.step_id:
            if resultat.question is not None and resultat.question not in BOUTONS_PAR_QUESTION:
                raise FicheIndisponible(f"question inconnue : {resultat.question}")
            if not resultat.instruction:
                raise FicheIndisponible("étape sans texte")
            # DecisionResult ne porte pas la source : on la relit (identifiants exacts).
            fiche = await self._appeler(self._obtenir_etape, resultat.protocol_id, resultat.step_id)
            return Etape(
                etape_id=f"{resultat.protocol_id}.{resultat.step_id}",
                question=resultat.question,
                texte=resultat.instruction,
                textes=traductions_relues(fiche),
                source=Source(**fiche.source.model_dump()),
                situation=resultat.situation,
                interne={"protocol_id": resultat.protocol_id, "step_id": resultat.step_id},
            )

        if resultat.question in ("repond_il", "respire_t_il"):
            return Etape(
                etape_id=f"triage.{resultat.question}",
                question=resultat.question,
                interne={"triage": dict(entree)},
            )

        if resultat.situation in SITUATIONS_TERMINALES:
            return Etape(etape_id=f"fin.{resultat.situation}", situation=resultat.situation,
                         terminale=resultat.situation)

        raise ServiceIndisponible("résultat de l'arbre inattendu")


# --------------------------------------------------------------------------- #
# Parcours fictif (développement local et tests) : mêmes questions, textes [TEST]
# --------------------------------------------------------------------------- #

SOURCE_FICTIVE = Source(organisme="[TEST] Aucun – texte fictif", reference="[TEST] lot C")

# etape_id -> (texte, question, {bouton: etape_id suivante | "ambigu" | "hors_perimetre"})
ETAPES_FICTIVES: dict[str, tuple[str | None, str | None, dict[str, str]]] = {
    "triage.repond_il": (None, "repond_il",
                         {"oui": "hors_perimetre", "non": "triage.respire_t_il", "ne_sait_pas": "ambigu"}),
    "triage.respire_t_il": (None, "respire_t_il",
                            {"oui": "inconscience.etape_1", "non": "arret_cardiaque.etape_1",
                             "anormale": "arret_cardiaque.etape_1", "ne_sait_pas": "ambigu"}),
    "inconscience.etape_1": ("[TEST] Étape fictive inconscience 1 : aucune consigne réelle.",
                             "traumatisme_possible",
                             {"oui": "inconscience.etape_2", "non": "inconscience.etape_2",
                              "ne_sait_pas": "inconscience.etape_2"}),
    "inconscience.etape_2": ("[TEST] Étape fictive inconscience 2 : aucune consigne réelle.",
                             "respire_t_il",
                             {"oui": "inconscience.etape_3", "non": "arret_cardiaque.etape_1",
                              "anormale": "arret_cardiaque.etape_1", "ne_sait_pas": "ambigu"}),
    "inconscience.etape_3": ("[TEST] Fin fictive inconscience : restez avec la personne.", None, {}),
    "arret_cardiaque.etape_1": ("[TEST] Étape fictive arrêt 1 : aucune consigne réelle.", "continuer",
                                {"fait": "arret_cardiaque.etape_2"}),
    "arret_cardiaque.etape_2": ("[TEST] Fin fictive arrêt : suivez l'opérateur des secours.", None, {}),
}


class ParcoursFictif:
    """Même interface que ParcoursFiches, sans Qdrant ni LangGraph."""

    def __init__(self, etapes=ETAPES_FICTIVES):
        self.etapes = etapes

    def _etape(self, cible: str) -> Etape:
        if cible in SITUATIONS_TERMINALES:
            return Etape(etape_id=f"fin.{cible}", situation=cible, terminale=cible)
        texte, question, _ = self.etapes[cible]
        situation = cible.split(".")[0] if not cible.startswith("triage.") else None
        return Etape(etape_id=cible, question=question, texte=texte,
                     source=SOURCE_FICTIVE if texte else None, situation=situation)

    async def trier(self) -> Etape:
        return self._etape("triage.repond_il")

    async def entrer(self, situation: str) -> Etape:
        cible = f"{situation}.etape_1"
        if cible not in self.etapes:
            raise FicheIndisponible(situation)
        return self._etape(cible)

    async def repondre(self, etape: Etape, reponse: str) -> Etape:
        return self._etape(self.etapes[etape.etape_id][2][reponse])
