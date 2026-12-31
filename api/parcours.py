"""API du parcours (lot C, ticket S1-06).

Le modèle de langage ne sert qu'à classer le premier message. Les textes affichés
viennent d'un parcours fixe ; celui de ce fichier est FICTIF ([TEST]) et sera
remplacé par l'arbre de décision du lot B sans toucher aux routes.
"""

import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Protocol

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, ValidationError, WrapValidator

from api.classification import Message, classer

journal = logging.getLogger(__name__)

DUREE_SESSION = timedelta(hours=1)
DELAI_CLASSEMENT = 10  # secondes : la page affiche déjà les numéros d'urgence
NON_RENSEIGNE = "non renseigné"
SITUATION_PAR_DEFAUT = "inconscience"


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Modèles du contrat d'équipe
# --------------------------------------------------------------------------- #

class _Entree(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class PositionGPS(_Entree):
    type: Literal["gps"]
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    precision_m: float = Field(ge=0, le=100_000)


class PositionRepere(_Entree):
    type: Literal["repere"]
    texte: str = Field(min_length=1, max_length=200)


Position = Annotated[PositionGPS | PositionRepere, Field(discriminator="type")]


def _position_facultative(valeur: Any, suivant) -> Any:
    """Une position mal formée est ignorée : elle ne doit jamais bloquer le parcours."""
    try:
        return suivant(valeur)
    except ValidationError:
        return None


PositionFacultative = Annotated[Position | None, WrapValidator(_position_facultative)]


class DemandeSession(_Entree):
    langue: str = Field(default="fr", max_length=10)


class Session(BaseModel):
    session_id: str
    expire_le: str


class DemandeMessage(_Entree):
    session_id: str = Field(min_length=1, max_length=64)
    texte: str = Field(min_length=1, max_length=500)
    position: PositionFacultative = None


class DemandeReponse(_Entree):
    session_id: str = Field(min_length=1, max_length=64)
    etape_id: str = Field(min_length=1, max_length=64)
    reponse: str = Field(min_length=1, max_length=32)
    position: PositionFacultative = None


class Bouton(BaseModel):
    id: str
    libelle: str


class Source(BaseModel):
    organisme: str
    reference: str


class Consigne(BaseModel):
    etape_id: str
    situation: str
    consigne: str
    boutons: list[Bouton]
    source: Source
    fin: bool


class Bilan(BaseModel):
    conscience: str = NON_RENSEIGNE
    respiration: str = NON_RENSEIGNE
    mecanisme: str = NON_RENSEIGNE
    localisation: str = NON_RENSEIGNE
    situation: str = NON_RENSEIGNE


# --------------------------------------------------------------------------- #
# Parcours : seule partie à remplacer par le lot B (LangGraph)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Transition:
    suivante: str
    situation: str | None = None          # nouvelle situation, si elle change
    releves: dict[str, str] = field(default_factory=dict)  # champs du bilan


class Parcours(Protocol):
    def premiere_etape(self, situation: str) -> str: ...
    def consigne(self, etape_id: str, situation: str) -> Consigne: ...
    def repondre(self, etape_id: str, reponse: str) -> Transition | None:
        """None si la réponse n'est pas un bouton de l'étape."""


LIBELLES = {
    "oui": "Oui",
    "non": "Non",
    "ne_sait_pas": "Je ne sais pas",
    "fait": "C'est fait",
}
LIBELLES_RELEVES = {"oui": "oui", "non": "non", "ne_sait_pas": "ne sait pas"}

SOURCE_FICTIVE = Source(organisme="[TEST] Aucun – texte fictif", reference="[TEST] lot C sprint 1")

# etape_id -> (texte, {bouton: (étape suivante, nouvelle situation, champ du bilan)})
ETAPES_FICTIVES: dict[str, tuple[str, dict[str, tuple[str, str | None, str | None]]]] = {
    "alerte.appel": (
        "[TEST] Étape fictive « alerte » : texte provisoire en attente des fiches du lot B.",
        {"fait": ("inconscience.conscience", None, None)},
    ),
    "inconscience.conscience": (
        "[TEST] Question fictive « conscience » : texte provisoire en attente du lot B.",
        {b: ("inconscience.respiration", None, "conscience") for b in ("oui", "non", "ne_sait_pas")},
    ),
    "inconscience.respiration": (
        "[TEST] Question fictive « respiration » : texte provisoire en attente du lot B.",
        {
            "oui": ("inconscience.protocole", "inconscience", "respiration"),
            "non": ("arret.protocole", "arret_cardiaque", "respiration"),
            "ne_sait_pas": ("arret.protocole", "arret_cardiaque", "respiration"),
        },
    ),
    "inconscience.protocole": (
        "[TEST] Protocole fictif « inconscience » : aucune consigne réelle.",
        {"fait": ("fin.bilan", None, None)},
    ),
    "arret.protocole": (
        "[TEST] Protocole fictif « arrêt » : aucune consigne réelle.",
        {"fait": ("fin.bilan", None, None)},
    ),
    "fin.bilan": (
        "[TEST] Fin du parcours fictif. Restez avec la personne jusqu'à l'arrivée des secours.",
        {},
    ),
}


class ParcoursFictif:
    """Arbre fixe du sprint 1. Les boutons sont identifiés par id, jamais par libellé."""

    def __init__(self, etapes=ETAPES_FICTIVES):
        self.etapes = etapes

    def premiere_etape(self, situation: str) -> str:
        return "alerte.appel"

    def consigne(self, etape_id: str, situation: str) -> Consigne:
        texte, boutons = self.etapes[etape_id]
        return Consigne(
            etape_id=etape_id,
            situation=situation,
            consigne=texte,
            boutons=[Bouton(id=b, libelle=LIBELLES[b]) for b in boutons],
            source=SOURCE_FICTIVE,
            fin=not boutons,
        )

    def repondre(self, etape_id: str, reponse: str) -> Transition | None:
        choix = self.etapes[etape_id][1].get(reponse)
        if choix is None:
            return None
        suivante, situation, champ = choix
        releves = {champ: LIBELLES_RELEVES[reponse]} if champ else {}
        return Transition(suivante, situation, releves)


PARCOURS: Parcours = ParcoursFictif()


async def classer_situation(texte: str) -> str:
    """Situation proposée par le classement du lot A ; repli sûr en cas d'échec."""
    try:
        return (await classer(Message(texte=texte), delai=DELAI_CLASSEMENT)).situation
    except Exception:  # Ollama absent, sortie rejetée, texte refusé… : ne jamais planter
        journal.warning("Classement indisponible, repli sur %s", SITUATION_PAR_DEFAUT)
        return SITUATION_PAR_DEFAUT


# --------------------------------------------------------------------------- #
# Sessions en mémoire, sans compte ni texte libre conservé
# --------------------------------------------------------------------------- #

@dataclass
class EtatSession:
    expire_le: datetime
    langue: str
    etape_id: str | None = None
    situation: str | None = None
    releves: dict[str, str] = field(default_factory=dict)
    position: PositionGPS | PositionRepere | None = None


SESSIONS: dict[str, EtatSession] = {}


class ErreurParcours(Exception):
    def __init__(self, statut: int, code: str, message: str):
        self.statut, self.code, self.message = statut, code, message

    def reponse(self) -> JSONResponse:
        return JSONResponse({"erreur": {"code": self.code, "message": self.message}},
                            status_code=self.statut)


SESSION_INCONNUE = (404, "session_inconnue", "Session inconnue. Rechargez la page.")


def _purger() -> None:
    limite = maintenant() - DUREE_SESSION  # garder 1 h de plus pour signaler l'expiration
    for cle in [c for c, s in SESSIONS.items() if s.expire_le < limite]:
        del SESSIONS[cle]


def _session(session_id: str) -> EtatSession:
    etat = SESSIONS.get(session_id)
    if etat is None:
        raise ErreurParcours(*SESSION_INCONNUE)
    if etat.expire_le <= maintenant():
        raise ErreurParcours(410, "session_expiree", "Session expirée. Rechargez la page.")
    return etat


def _consigne(etat: EtatSession) -> Consigne:
    return PARCOURS.consigne(etat.etape_id, etat.situation)


def _localisation(position) -> str:
    if isinstance(position, PositionGPS):
        return f"GPS {position.lat:.5f}, {position.lon:.5f} (précision ± {position.precision_m:.0f} m)"
    if isinstance(position, PositionRepere):
        return f"Repère : {position.texte}"
    return NON_RENSEIGNE


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

class RouteParcours(APIRoute):
    """Erreurs au format du contrat, sans dépendre du gestionnaire global du lot A."""

    def get_route_handler(self):
        traiter = super().get_route_handler()
        chemin = self.path

        async def gerer(request: Request):
            try:
                return await traiter(request)
            except ErreurParcours as exc:
                return exc.reponse()
            except RequestValidationError as exc:
                return _erreur_validation(chemin, exc).reponse()

        return gerer


def _erreur_validation(chemin: str, exc: RequestValidationError) -> ErreurParcours:
    champs = {str(p) for e in exc.errors() for p in e.get("loc", ())}
    if "session_id" in champs:
        return ErreurParcours(*SESSION_INCONNUE)
    if chemin == "/api/message":
        return ErreurParcours(422, "pas_de_message", "Décrivez la situation en quelques mots (500 caractères au plus).")
    return ErreurParcours(422, "reponse_invalide", "Réponse non reconnue.")


router = APIRouter(prefix="/api", route_class=RouteParcours)


@router.post("/session", response_model=Session)
async def creer_session(demande: DemandeSession | None = None) -> Session:
    _purger()
    session_id = secrets.token_urlsafe(16)
    expire_le = maintenant() + DUREE_SESSION
    SESSIONS[session_id] = EtatSession(expire_le=expire_le, langue=(demande or DemandeSession()).langue)
    return Session(session_id=session_id, expire_le=expire_le.isoformat(timespec="seconds"))


@router.post("/message", response_model=Consigne)
async def recevoir_message(demande: DemandeMessage) -> Consigne:
    etat = _session(demande.session_id)
    if demande.position is not None:
        etat.position = demande.position
    if etat.etape_id is None:
        situation = await classer_situation(demande.texte)
        if etat.etape_id is None:  # un autre envoi a pu démarrer pendant le classement
            etat.situation = situation
            etat.etape_id = PARCOURS.premiere_etape(situation)
    # Un message de plus ne fait pas avancer le parcours.
    return _consigne(etat)


@router.post("/reponse", response_model=Consigne)
async def recevoir_reponse(demande: DemandeReponse) -> Consigne:
    etat = _session(demande.session_id)
    if demande.position is not None:
        etat.position = demande.position
    if etat.etape_id is None:
        raise ErreurParcours(409, "pas_de_message", "Décrivez d'abord la situation.")
    if demande.etape_id != etat.etape_id:  # double clic ou écran périmé
        return _consigne(etat)
    transition = PARCOURS.repondre(etat.etape_id, demande.reponse)
    if transition is None:
        raise ErreurParcours(422, "reponse_invalide", "Réponse non reconnue pour cette étape.")
    etat.etape_id = transition.suivante
    if transition.situation:
        etat.situation = transition.situation
    etat.releves.update(transition.releves)
    return _consigne(etat)


@router.get("/bilan", response_model=Bilan)
async def bilan(session_id: str) -> Bilan:
    etat = _session(session_id)
    return Bilan(
        **{k: v for k, v in etat.releves.items() if k in Bilan.model_fields},
        localisation=_localisation(etat.position),
        situation=etat.situation or NON_RENSEIGNE,
    )
