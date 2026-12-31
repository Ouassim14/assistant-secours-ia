"""Indices linguistiques pour départager des exemples sémantiquement proches."""

import re

from api.recherche import normaliser

# La présence du mot « respiration » seule n'indique jamais son absence.
_ARRET = re.compile(
    r"arret cardiaque|c[œo]e?ur (?:vient de s arreter|s est arrete|ne bat plus)|plus de pouls|"
    r"توقف (?:في |ف)?القلب|توقف قلب|قلب\w* (?:ديالو )?(?:حبس|ما بقاش كيضرب)|"
    r"لا (?:يوجد )?نبض|ما (?:بقا|كاين) (?:لا )?نبض|قلبه لا ينبض"
)
_SOUFFLE = re.compile(
    r"\b(?:ne )?respire (?:pas|plus|anormalement)|respiration (?:est )?(?:absente|anormale|a cesse)|"
    r"(?:cesse|arrete) de respirer|(?:pas de|aucune|sans) respiration|(?:ni|aucun) souffle|"
    r"(?:لا |دون |بلا )(?:(?:ي|ت)تنفس|تنفس)|توقف (?:ال)?تنفس|تنفس\w* غير طبيعي|"
    r"ما ?ك[يت]تنفسش|ما ?ك[يت]نفسش|ما بقات? .{0,18}ولا كتنفس|"
    r"حبس (?:ليه |ليها )?النفس|النفس حبس|نفس\w* ماشي عادي|بلا نفس"
)
_REACTION = re.compile(
    r"inconscient|sans connaissance|perdu connaissance|evanoui|dans les pommes|"
    r"(?:ne )?(?:repond|reagit|se reveille|bouge) (?:pas|plus)|"
    r"(?:aucune|sans) reaction|inanim[eé]|inerte|ecroul|"
    r"وعي|غير واع|مغم[ىي]|اغمي|فقد\w* .?وعي|لا (?:ي|ت)(?:رد|ستجيب|ستيقظ|تحرك)|"
    r"لا استجابة|انهار|غشية|بلا حركة|ما ?(?:بقا[تش]* )?ك?[يت](?:جاوب|رد|فيق|تحرك|حرك)"
)
_AVC = re.compile(r"\bavc\b|vasculaire cerebral|(?:جلطة|سكتة) (?:دماغية|فالمخ|فالدماغ)")
_VISAGE = re.compile(r"visage|bouche|وجه|فم")
_MEMBRE = re.compile(r"bras|faiblesse|paralys|ذراع|يد[هو]|شل|ضعف")
_PAROLE = re.compile(r"parl|نطق|كلام|لسان|هضر")
_DOUTE = re.compile(
    r"(?:sais pas|ignore|pas sur|pas certaine?).{0,40}(?:dort|endormi)|واش ناعس|هل هو نايم"
)
_VAGUE = re.compile(
    r"(?:(?:aidez moi|au secours|vite|svp|help|urgence|depechez vous|عاونوني|عافاكم|النجدة|ساعدوني) *)+|"
    r"(?:il y a |je vois )?(?:quelqu un|un homme|une femme|une personne|il|elle) (?:est )?(?:par terre|au sol|allongee?)|"
    r"(?:il|elle) va mal(?: je (?:ne )?comprends? pas ce qui se passe)?"
)


def indice(texte: str) -> str | None:
    """Un indice limite les choix du modèle, avec possibilité de s'abstenir."""
    t = normaliser(texte)
    if _VAGUE.fullmatch(t) or _DOUTE.search(t):
        return "ambigu"
    if re.search(r"pas (?:un |d )?(?:avc|arret cardiaque|inconscient|etouffement)|ليس (?:هناك )?(?:جلطة|توقف)", t):
        return "ambigu"
    if _ARRET.search(t) or (_REACTION.search(t) and _SOUFFLE.search(t)):
        return "arret_cardiaque"
    if re.search(r"\b(?:suffoque|etouff\w*|fausse route)\b|اختنق|يختنق|تخنق", t):
        return "etouffement"
    if re.search(r"\b(?:brulure[s]?|brul[eé](?:e|s|es|r)?|ebouillant\w*)\b|حروق|احترق|تحرق", t):
        return "brulure"
    if _AVC.search(t) or sum(bool(rx.search(t)) for rx in (_VISAGE, _MEMBRE, _PAROLE)) >= 2:
        # Une brûlure au bras ou au visage ne suffit pas à sélectionner l'AVC.
        if _AVC.search(t) or re.search(r"travers|deform|asymetr|tombe|faibl|ne leve plus|paralys|tordu|ضعف|شل|تدلى|طاح|تعوج|اعوج", t):
            return "avc"
    if _REACTION.search(t):
        return "inconscience"
    return None
