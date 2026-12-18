"""Outils de normalisation de texte et de nombres au format français."""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "eurl", "sa", "snc", "sci", "sca", "scop", "ei", "eirl", "ste", "societe"}


def sans_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normaliser_nom(nom):
    """Nom de société comparable : minuscules, sans accents, sans mention entre parenthèses,
    sans ponctuation ni forme juridique. « Mécanique Rousseau SAS (fictif) » -> « mecanique rousseau »."""
    if not nom:
        return ""
    s = sans_accents(str(nom)).lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    mots = [m for m in s.split() if m not in FORMES_JURIDIQUES]
    return " ".join(mots)


def normaliser_ref(ref):
    """Référence comparable : majuscules, sans espaces ni séparateurs (_ - . /)."""
    if not ref:
        return ""
    return re.sub(r"[\s_\-./]+", "", sans_accents(str(ref)).upper())


def lire_decimal(texte):
    """Lit « 21,80 », « 21.80 », « 1 234,50 » ou « 1.234,50 ». Renvoie None si vide,
    lève ValueError si illisible."""
    if texte is None:
        return None
    s = str(texte).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace("€", "")
    if s == "":
        return None
    if "," in s and "." in s:
        # le dernier séparateur est le séparateur décimal
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(f"nombre illisible : « {texte} »")
