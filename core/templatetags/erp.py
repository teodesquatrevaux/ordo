from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.utils.html import format_html

register = template.Library()


def _fr(valeur, decimales=2):
    if valeur in (None, ""):
        return ""
    d = Decimal(valeur).quantize(Decimal(1).scaleb(-decimales), ROUND_HALF_UP)
    signe = "-" if d < 0 else ""
    entier, _, frac = f"{abs(d):f}".partition(".")
    groupes = []
    while len(entier) > 3:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    groupes.insert(0, entier)
    s = "\u202f".join(groupes)
    return f"{signe}{s},{frac}" if decimales else f"{signe}{s}"


@register.filter
def euros(valeur):
    """1234.5 -> « 1 234,50 € »"""
    if valeur in (None, ""):
        return "—"
    return f"{_fr(valeur)} €"


@register.filter
def montant(valeur, decimales=2):
    return _fr(valeur, int(decimales))


@register.filter
def prix(valeur):
    """Prix unitaire : 2 décimales, ou 4 si nécessaire (28,025 -> 28,0250)."""
    if valeur in (None, ""):
        return ""
    d = Decimal(valeur)
    if d == d.quantize(Decimal("0.01")):
        return _fr(d, 2)
    # au-delà de 2 décimales, seulement les chiffres utiles : 28,0250 -> 28,025
    decimales = max(2, -d.normalize().as_tuple().exponent)
    return _fr(d, min(decimales, 4))


@register.filter
def pct(valeur):
    if valeur in (None, ""):
        return ""
    d = Decimal(valeur)
    return (_fr(d, 0) if d == d.to_integral() else _fr(d, 2 if d * 10 != (d * 10).to_integral() else 1)) + " %"


COULEURS_STATUT = {
    "brouillon": "secondary", "confirmee": "primary", "en_preparation": "info", "partiellement_expediee": "info",
    "expediee": "success", "partiellement_facturee": "warning", "facturee": "success", "soldee": "dark", "annulee": "danger",
    "a_controler": "warning", "partiel": "info", "valide": "success", "rejete": "danger",
}


@register.simple_tag
def badge_statut(code, libelle):
    return format_html('<span class="badge text-bg-{}">{}</span>', COULEURS_STATUT.get(code, "secondary"), libelle)


@register.filter
def get(d, cle):
    try:
        return d.get(cle)
    except AttributeError:
        return None


@register.simple_tag(takes_context=True)
def url_tri(context, champ):
    req = context["request"]
    params = req.GET.copy()
    actuel = params.get("tri", "")
    params["tri"] = ("-" + champ) if actuel == champ else champ
    params.pop("page", None)
    return "?" + params.urlencode()
