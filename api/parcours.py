"""API du parcours (lot C).

Le modèle de langage ne sert qu'à classer le premier message. Les consignes viennent
des fiches du lot B via l'arbre de décision (api/adaptateur.py). Les seuls textes écrits
ici sont des questions fermées et des messages de repli sans aucun geste médical ;
ils commencent par « [TEST] » tant qu'ils n'ont pas été relus.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, ValidationError, WrapValidator

from api.adaptateur import (
    Etape,
    FicheIndisponible,
    Parcours,
    ParcoursFiches,
    SITUATIONS_CONSCIENTES,
    Source,
)
from api.classification import Message, classer
from api.voix import TAILLE_MAX_AUDIO, AudioIllisible, VoixIndisponible, transcrire

journal = logging.getLogger(__name__)

DUREE_SESSION = timedelta(hours=1)
INTERVALLE_PURGE = 60  # secondes : position et bilan effacés au plus 1 min après la fin
DELAI_CLASSEMENT = 10  # secondes : la page affiche déjà les numéros d'urgence
NON_RENSEIGNE = "non renseigné"
SITUATION_PAR_DEFAUT = "inconscience"
LANGUES = ("fr", "ar", "ary")  # français, arabe standard, darija
COOKIE = "secours_session"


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
    langue: str


class DemandeMessage(_Entree):
    session_id: str | None = Field(default=None, max_length=64)  # facultatif : le cookie fait foi
    texte: str = Field(min_length=1, max_length=500)
    position: PositionFacultative = None


class DemandeReponse(_Entree):
    session_id: str | None = Field(default=None, max_length=64)
    etape_id: str = Field(min_length=1, max_length=64)
    reponse: str = Field(min_length=1, max_length=32)
    position: PositionFacultative = None


class DemandeLangue(_Entree):
    langue: Literal["fr", "ar", "ary"]


class Bouton(BaseModel):
    id: str
    libelle: str


class Consigne(BaseModel):
    etape_id: str
    situation: str
    consigne: str
    question: str | None = None         # question fermée affichée sous le texte de la fiche
    question_id: str | None = None      # code de la question (traduction côté page)
    boutons: list[Bouton]
    source: Source
    fin: bool
    langue_consigne: str = "fr"         # langue réelle du texte (repli français si pas de traduction relue)
    repli: bool = False                 # aucune consigne validée : numéros d'urgence seulement


class EtatParcours(BaseModel):
    langue: str
    expire_le: str
    etape: Consigne | None


class Bilan(BaseModel):
    conscience: str = NON_RENSEIGNE
    respiration: str = NON_RENSEIGNE
    mecanisme: str = NON_RENSEIGNE
    localisation: str = NON_RENSEIGNE
    situation: str = NON_RENSEIGNE


class Transcription(BaseModel):
    texte: str


# --------------------------------------------------------------------------- #
# Textes propres au lot C : questions fermées et replis, sans aucun geste
# --------------------------------------------------------------------------- #

QUESTIONS = {
    "repond_il": "[TEST] La personne répond-elle quand vous lui parlez ?",
    "respire_t_il": "[TEST] La personne respire-t-elle ?",
    "traumatisme_possible": "[TEST] Y a-t-il pu avoir un choc, une chute ou un accident ?",
    "besoin_aide": "[TEST] Une personne a-t-elle besoin d'aide en ce moment ?",
    "choix_situation": "[TEST] Quelle situation correspond le mieux ?",
    # Questions des fiches du lot B dont le texte ne pose pas toujours la question.
    "repond_encore": "[TEST] La personne répond-elle toujours ?",
    "toux_efficace": "[TEST] La personne peut-elle encore tousser fort ?",
    "etat_obstruction": "[TEST] Où en est l'obstruction ?",
    "grossesse_ou_abdomen_inaccessible": "[TEST] La personne est-elle enceinte, ou impossible à entourer avec vos bras ?",
    "objet_plante": "[TEST] Un objet est-il planté dans la plaie ?",
    "saignement_controle": "[TEST] Le saignement est-il maîtrisé ?",
    "cause_brulure": "[TEST] Quelle est la cause de la brûlure ?",
}
TEXTE_REPLI = ("[TEST] Aucune consigne validée n'est disponible pour cette situation. "
               "Restez en ligne avec les secours (141, 15 ou 112) et suivez les instructions de l'opérateur.")
TEXTE_INDISPONIBLE = ("[TEST] Le service des consignes ne répond pas. "
                      "Restez en ligne avec les secours (141, 15 ou 112). Vous pouvez réessayer.")
TEXTE_SUSPENDU = ("[TEST] Le guidage ne couvre pas cette situation. Si quelqu'un est en danger, "
                  "appelez le 141, le 15 ou le 112. Votre position reste affichée.")

LIBELLES = {
    "oui": "Oui",
    "non": "Non",
    "ne_sait_pas": "Je ne sais pas",
    "anormale": "Respiration anormale",
    "fait": "C'est fait",
    "reessayer": "Réessayer",
    "inconscience": "Inconscience",
    "arret_cardiaque": "Arrêt cardiaque",
    "etouffement": "Étouffement",
    "hemorragie": "Hémorragie",
    "brulure": "Brûlure",
    "avc": "AVC",
    "aucune": "Aucune de ces situations",
    "liberee": "C'est débloqué",
    "persiste": "Toujours bloqué",
    "inconscient": "Ne répond plus",
    "thermique": "Chaleur, flamme ou liquide chaud",
    "chimique": "Produit chimique",
    "electrique": "Électricité",
}
CHOIX_SITUATIONS = ("inconscience", "arret_cardiaque", "etouffement", "hemorragie", "brulure", "avc")
SITUATIONS_AVEC_FICHE = CHOIX_SITUATIONS  # six fiches du lot B (S2-B2)

SOURCE_LOT_C = Source(organisme="[TEST] Assistant secours IA – lot C",
                      reference="[TEST] question de tri ou message de repli, non relu")

AMBIGU_QUESTION = Etape("ambigu.question", question="besoin_aide",
                        boutons=("oui", "non", "ne_sait_pas"), situation="ambigu")
AMBIGU_CHOIX = Etape("ambigu.choix", question="choix_situation",
                     boutons=(*CHOIX_SITUATIONS, "aucune"), situation="ambigu")
SUSPENDU = Etape("fin.suspendu", texte=TEXTE_SUSPENDU, boutons=(), situation="hors_perimetre")
REPLI_DEFINITIF = Etape("fin.repli", texte=TEXTE_REPLI, boutons=())
REPLI_SERVICE = Etape("repli.service", texte=TEXTE_INDISPONIBLE, boutons=("reessayer",))
ETAPES_REPLI = (REPLI_DEFINITIF.etape_id, REPLI_SERVICE.etape_id)

# question -> (champ du bilan, valeur par bouton)
RELEVES = {
    "repond_il": ("conscience", {"oui": "répond", "non": "ne répond pas", "ne_sait_pas": "ne sait pas"}),
    "respire_t_il": ("respiration", {"oui": "respire", "non": "ne respire pas",
                                     "anormale": "respiration anormale", "ne_sait_pas": "ne sait pas"}),
    "traumatisme_possible": ("mecanisme", {"oui": "traumatisme possible", "non": "pas de traumatisme signalé",
                                           "ne_sait_pas": "traumatisme incertain"}),
    "repond_encore": ("conscience", {"oui": "répond", "non": "ne répond pas", "ne_sait_pas": "ne sait pas"}),
    "etat_obstruction": ("conscience", {"inconscient": "ne répond pas"}),
}

# Parcours actif : l'arbre du lot B par défaut ; api/dev.py et les tests le remplacent.
PARCOURS: Parcours | None = None


def parcours_actif() -> Parcours:
    global PARCOURS
    if PARCOURS is None:
        PARCOURS = ParcoursFiches()
    return PARCOURS


async def classer_situation(texte: str) -> str:
    """Situation proposée par le classement du lot A ; repli sûr en cas d'échec."""
    try:
        return (await classer(Message(texte=texte), delai=DELAI_CLASSEMENT)).situation
    except Exception:  # Ollama absent, sortie rejetée, texte refusé… : ne jamais planter
        journal.warning("Classement indisponible, repli sur %s", SITUATION_PAR_DEFAUT)
        return SITUATION_PAR_DEFAUT


# --------------------------------------------------------------------------- #
# Sessions en mémoire et jeton JWT anonyme (HS256, bibliothèque standard)
# --------------------------------------------------------------------------- #

@dataclass
class EtatSession:
    expire_le: datetime
    langue: str = "fr"
    etape: Etape | None = None
    situation: str | None = None
    releves: dict[str, str] = field(default_factory=dict)
    position: PositionGPS | PositionRepere | None = None
    reprise: tuple | None = None       # action à rejouer après une panne passagère
    verrou: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


SESSIONS: dict[str, EtatSession] = {}
_SECRET = os.getenv("SESSION_SECRET", "").encode() or secrets.token_bytes(32)
_ENTETE = {"alg": "HS256", "typ": "JWT"}


def _b64(donnees: bytes) -> str:
    return base64.urlsafe_b64encode(donnees).rstrip(b"=").decode()


def _deb64(texte: str) -> bytes:
    return base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4))


def _json(objet) -> bytes:
    return json.dumps(objet, separators=(",", ":")).encode()


def emettre_jeton(session_id: str, expire_le: datetime) -> str:
    corps = {"sid": session_id, "iat": int(maintenant().timestamp()), "exp": int(expire_le.timestamp())}
    signe = f"{_b64(_json(_ENTETE))}.{_b64(_json(corps))}"
    signature = hmac.new(_SECRET, signe.encode(), hashlib.sha256).digest()
    return f"{signe}.{_b64(signature)}"


def lire_jeton(jeton: str) -> dict | None:
    """Charge utile si la signature est authentique (expiration non vérifiée ici)."""
    try:
        entete, corps, signature = jeton.split(".")
        attendue = hmac.new(_SECRET, f"{entete}.{corps}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(attendue, _deb64(signature)):
            return None
        if json.loads(_deb64(entete)) != _ENTETE:
            return None
        donnees = json.loads(_deb64(corps))
        if not isinstance(donnees.get("sid"), str) or not isinstance(donnees.get("exp"), int):
            return None
        return donnees
    except (ValueError, TypeError, AttributeError):
        return None


class ErreurParcours(Exception):
    def __init__(self, statut: int, code: str, message: str):
        self.statut, self.code, self.message = statut, code, message

    def reponse(self) -> JSONResponse:
        return JSONResponse({"erreur": {"code": self.code, "message": self.message}},
                            status_code=self.statut)


NON_AUTORISE = (401, "non_autorise", "Session absente ou invalide. Rechargez la page.")
SESSION_INCONNUE = (401, "session_inconnue", "Session inconnue. Rechargez la page.")
SESSION_EXPIREE = (401, "session_expiree", "Session expirée. Rechargez la page.")


def _purger() -> None:
    """Supprime les sessions terminées, avec leur position et leur bilan."""
    instant = maintenant()
    for cle in [c for c, s in SESSIONS.items() if s.expire_le <= instant]:
        del SESSIONS[cle]


def _authentifier(request: Request) -> tuple[str, EtatSession]:
    _purger()
    jeton = request.cookies.get(COOKIE)
    donnees = lire_jeton(jeton) if jeton else None
    if donnees is None:
        raise ErreurParcours(*NON_AUTORISE)
    if donnees["exp"] <= maintenant().timestamp():
        raise ErreurParcours(*SESSION_EXPIREE)
    etat = SESSIONS.get(donnees["sid"])
    if etat is None:
        raise ErreurParcours(*SESSION_INCONNUE)
    return donnees["sid"], etat


Authentifie = Annotated[tuple[str, EtatSession], Depends(_authentifier)]


def _verifier_identifiant(auth: tuple[str, EtatSession], session_id: str | None) -> EtatSession:
    if session_id is not None and session_id != auth[0]:
        raise ErreurParcours(*NON_AUTORISE)
    return auth[1]


def _poser_cookie(request: Request, response: Response, jeton: str, expire_le: datetime) -> None:
    https = (request.url.scheme == "https"
             or request.headers.get("x-forwarded-proto", "").lower() == "https")
    response.set_cookie(
        COOKIE, jeton,
        max_age=max(0, round((expire_le - maintenant()).total_seconds())),
        path="/api", httponly=True, samesite="strict", secure=https,
    )


# --------------------------------------------------------------------------- #
# Guidage : ambiguïté, suspension et repli autour du parcours actif
# --------------------------------------------------------------------------- #

async def _executer(etat: EtatSession, action: tuple) -> Etape:
    """Appelle le parcours ; toute panne mène à un repli sans geste médical."""
    parcours = parcours_actif()
    try:
        if action[0] == "trier":
            etape = await parcours.trier()
        elif action[0] == "entrer":
            etape = await parcours.entrer(action[1])
        else:
            etape = await parcours.repondre(action[1], action[2])
    except FicheIndisponible as exc:
        journal.warning("Fiche indisponible (%s) : repli", exc)
        etat.reprise = None
        return REPLI_DEFINITIF
    except Exception as exc:
        journal.warning("Parcours indisponible (%s) : repli", type(exc).__name__)
        etat.reprise = action
        return REPLI_SERVICE
    etat.reprise = None
    if etape.terminale == "ambigu":
        return AMBIGU_CHOIX  # l'arbre a déjà posé ses questions fermées
    if etape.terminale == "hors_perimetre":
        return SUSPENDU
    return etape


async def _demarrer(etat: EtatSession, situation: str) -> Etape:
    if situation == "ambigu":
        return AMBIGU_QUESTION
    if situation == "hors_perimetre":
        return SUSPENDU
    if situation in SITUATIONS_CONSCIENTES:
        # Classement du lot A : l'arbre demande « répond-elle ? » avant d'ouvrir la fiche.
        return await _executer(etat, ("entrer", situation))
    return await _executer(etat, ("trier",))


async def _avancer(etat: EtatSession, etape: Etape, reponse: str) -> Etape:
    if etape.etape_id == AMBIGU_QUESTION.etape_id:
        return SUSPENDU if reponse == "non" else AMBIGU_CHOIX
    if etape.etape_id == AMBIGU_CHOIX.etape_id:
        if reponse == "aucune":
            return SUSPENDU
        etat.situation = reponse
        if reponse in SITUATIONS_AVEC_FICHE:
            return await _executer(etat, ("entrer", reponse))
        return REPLI_DEFINITIF  # pas de fiche pour cette situation
    if etape.etape_id == REPLI_SERVICE.etape_id:
        return await _executer(etat, etat.reprise or ("trier",))
    return await _executer(etat, ("repondre", etape, reponse))


def _aller(etat: EtatSession, etape: Etape) -> None:
    etat.etape = etape
    if etape.situation:
        etat.situation = etape.situation


def _relever(etat: EtatSession, etape: Etape, reponse: str) -> None:
    if etape.question in RELEVES:
        champ, valeurs = RELEVES[etape.question]
        if reponse in valeurs:
            etat.releves[champ] = valeurs[reponse]


def _consigne(etat: EtatSession) -> Consigne:
    etape = etat.etape
    langue = etat.langue
    question = None
    question_id = etape.question if etape.question != "continuer" else None
    if etape.texte:
        traduit = langue != "fr" and langue in etape.textes
        texte = etape.textes[langue] if traduit else etape.texte
        langue_consigne = langue if traduit else "fr"
        if etape.question and etape.question != "continuer":
            question = QUESTIONS.get(etape.question)
    else:
        texte, langue_consigne = QUESTIONS[etape.question], "fr"
    return Consigne(
        etape_id=etape.etape_id,
        situation=etat.situation or "ambigu",
        consigne=texte,
        question=question,
        question_id=question_id,
        boutons=[Bouton(id=b, libelle=LIBELLES[b]) for b in etape.ids_boutons()],
        source=etape.source or SOURCE_LOT_C,
        fin=not etape.ids_boutons(),
        langue_consigne=langue_consigne,
        repli=etape.etape_id in ETAPES_REPLI,
    )


def _etat_parcours(etat: EtatSession) -> EtatParcours:
    return EtatParcours(
        langue=etat.langue,
        expire_le=etat.expire_le.isoformat(timespec="seconds"),
        etape=_consigne(etat) if etat.etape else None,
    )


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
        return ErreurParcours(*NON_AUTORISE)
    if chemin == "/api/message":
        return ErreurParcours(422, "pas_de_message", "Décrivez la situation en quelques mots (500 caractères au plus).")
    if chemin == "/api/langue":
        return ErreurParcours(422, "langue_invalide", "Langue attendue : fr, ar ou ary.")
    return ErreurParcours(422, "reponse_invalide", "Réponse non reconnue.")


async def _purge_periodique() -> None:
    while True:
        await asyncio.sleep(INTERVALLE_PURGE)
        _purger()


@asynccontextmanager
async def _cycle(app):
    tache = asyncio.create_task(_purge_periodique())
    try:
        yield
    finally:
        tache.cancel()


router = APIRouter(prefix="/api", route_class=RouteParcours, lifespan=_cycle)


@router.post("/session", response_model=Session)
async def creer_session(request: Request, response: Response,
                        demande: DemandeSession | None = None) -> Session:
    _purger()
    langue = (demande or DemandeSession()).langue
    session_id = secrets.token_urlsafe(16)
    expire_le = maintenant() + DUREE_SESSION
    SESSIONS[session_id] = EtatSession(expire_le=expire_le, langue=langue if langue in LANGUES else "fr")
    _poser_cookie(request, response, emettre_jeton(session_id, expire_le), expire_le)
    return Session(session_id=session_id, expire_le=expire_le.isoformat(timespec="seconds"),
                   langue=SESSIONS[session_id].langue)


@router.get("/etape", response_model=EtatParcours)
async def etape_en_cours(auth: Authentifie) -> EtatParcours:
    """Reprise après un appel ou un rechargement de la page."""
    return _etat_parcours(auth[1])


@router.post("/langue", response_model=EtatParcours)
async def changer_langue(demande: DemandeLangue, auth: Authentifie) -> EtatParcours:
    etat = auth[1]
    etat.langue = demande.langue  # l'étape en cours ne change pas
    return _etat_parcours(etat)


@router.post("/message", response_model=Consigne)
async def recevoir_message(demande: DemandeMessage, auth: Authentifie) -> Consigne:
    etat = _verifier_identifiant(auth, demande.session_id)
    if demande.position is not None:
        etat.position = demande.position
    async with etat.verrou:
        if etat.etape is None:
            etat.situation = await classer_situation(demande.texte)
            _aller(etat, await _demarrer(etat, etat.situation))
        # Un message de plus ne fait pas avancer le parcours.
        return _consigne(etat)


@router.post("/reponse", response_model=Consigne)
async def recevoir_reponse(demande: DemandeReponse, auth: Authentifie) -> Consigne:
    etat = _verifier_identifiant(auth, demande.session_id)
    if demande.position is not None:
        etat.position = demande.position
    async with etat.verrou:
        etape = etat.etape
        if etape is None:
            raise ErreurParcours(409, "pas_de_message", "Décrivez d'abord la situation.")
        if demande.etape_id != etape.etape_id:  # double clic ou écran périmé
            return _consigne(etat)
        if demande.reponse not in etape.ids_boutons():  # l'arbre n'est pas appelé
            raise ErreurParcours(422, "reponse_invalide", "Réponse non reconnue pour cette étape.")
        _relever(etat, etape, demande.reponse)
        _aller(etat, await _avancer(etat, etape, demande.reponse))
        return _consigne(etat)


@router.get("/bilan", response_model=Bilan)
async def bilan(auth: Authentifie, session_id: str | None = None) -> Bilan:
    etat = _verifier_identifiant(auth, session_id)
    return Bilan(
        **{k: v for k, v in etat.releves.items() if k in ("conscience", "respiration", "mecanisme")},
        localisation=_localisation(etat.position),
        situation=etat.situation or NON_RENSEIGNE,
    )


@router.post("/voix", response_model=Transcription)
async def voix(request: Request, auth: Authentifie, langue: str | None = None) -> Transcription:
    """Audio brut (audio/webm, audio/ogg…) -> texte, par le service local voice/."""
    type_audio = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if not type_audio.startswith("audio/"):
        raise ErreurParcours(415, "audio_invalide", "Format audio attendu.")
    audio = bytearray()
    async for morceau in request.stream():
        audio += morceau
        if len(audio) > TAILLE_MAX_AUDIO:
            raise ErreurParcours(413, "audio_trop_long", "Enregistrement trop long.")
    if not audio:
        raise ErreurParcours(422, "audio_invalide", "Enregistrement vide.")
    try:
        texte = await transcrire(bytes(audio), type_audio, langue if langue in LANGUES else auth[1].langue)
    except AudioIllisible:
        raise ErreurParcours(422, "audio_invalide",
                             "Enregistrement non compris : réessayez ou utilisez le clavier.") from None
    except VoixIndisponible:
        raise ErreurParcours(503, "voix_indisponible",
                             "Reconnaissance vocale indisponible : utilisez le clavier ou les boutons.") from None
    return Transcription(texte=texte)
