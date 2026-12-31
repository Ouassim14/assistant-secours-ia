"""Masquage local en amont de la recherche et du modèle. Aucune télémétrie."""

import regex
from presidio_analyzer import Pattern, PatternRecognizer
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

# Reconnaisseurs autonomes, sans moteur distant ni téléchargement au démarrage.
_NOM = r"[\p{L}][\p{L}’'-]{1,35}"
_PERSONNES = PatternRecognizer(
    supported_entity="PERSON",
    patterns=[
        Pattern("nom annoncé", rf"(?i:\b(?:je m['’]appelle|mon nom est|nom|monsieur|madame|m\.|mme|اسمي|سميتي|السيد|السيدة|كنسمي))\s*:?\s+{_NOM}(?:\s+{_NOM})?", 0.95),
        Pattern("nom composé", r"\b(?!(?:AVC|SOS)\b)\p{Lu}[\p{L}’'-]{1,35}(?:[ \t]+(?!(?:AVC|SOS)\b)\p{Lu}[\p{L}’'-]{1,35}){1,3}\b", 0.8),
    ],
    global_regex_flags=regex.MULTILINE,
)
_NUMEROS = PatternRecognizer(
    supported_entity="PHONE_NUMBER",
    patterns=[Pattern("numéro ou identifiant", r"(?<!\d)(?:\+?\d[\s()./-]*){5,19}\d(?!\d)", 0.9)],
)
_ANONYMISER = AnonymizerEngine()
_OPERATEURS = {
    "PERSON": OperatorConfig("replace", {"new_value": "[nom]"}),
    "PHONE_NUMBER": OperatorConfig("replace", {"new_value": "[numéro]"}),
}


def masquer(texte: str) -> str:
    resultats = [
        detection
        for analyseur in (_PERSONNES, _NUMEROS)
        for detection in analyseur.analyze(texte, entities=list(_OPERATEURS))
    ]
    if not resultats:
        return texte
    return _ANONYMISER.anonymize(
        text=texte, analyzer_results=resultats, operators=_OPERATEURS
    ).text
