"""Journal d'audit : qui a modifié quoi et quand.

Les modèles déclarés dans AUDITES sont suivis automatiquement (création, modification champ par champ,
suppression) via les signaux Django. L'utilisateur et l'origine (écran, API, import, script) viennent d'un
contexte posé par le middleware, la vue API ou les commandes de gestion.
"""
import contextvars
import datetime
import decimal
from contextlib import contextmanager

from django.apps import apps
from django.db.models.signals import post_delete, post_save, pre_save

_contexte = contextvars.ContextVar("audit_contexte", default=None)

# modèle -> champs ignorés
AUDITES = {
    "catalogue.Article": {"cree_le", "modifie_le"},
    "tiers.Client": {"nom_normalise", "cree_le"},
    "tiers.RemiseClient": set(),
    "tiers.AliasArticleClient": {"ref_client_normalisee"},
    "tiers.NomAlternatifClient": {"libelle_normalise"},
    "ventes.Commande": {"cree_le", "modifie_le"},
    "ventes.LigneCommande": {"donnees_import"},
    "stock.StockArticle": set(),
    "expeditions.BonLivraison": {"cree_le"},
    "expeditions.LigneBL": set(),
    "facturation.Facture": {"cree_le", "details_tva"},
    "facturation.Reglement": {"saisi_le"},
    "achats.CommandeFournisseur": {"cree_le"},
    "achats.LigneCF": set(),
    "achats.Reception": {"cree_le"},
}


@contextmanager
def contexte_audit(utilisateur=None, origine="écran", request=None):
    jeton = _contexte.set({"utilisateur": utilisateur, "origine": origine, "request": request})
    try:
        yield
    finally:
        _contexte.reset(jeton)


def _qui():
    ctx = _contexte.get() or {}
    user = ctx.get("utilisateur")
    if user is None and ctx.get("request") is not None:
        user = getattr(ctx["request"], "user", None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    return user, ctx.get("origine", "script")


def _valeur(v):
    if v is None:
        return None
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    if isinstance(v, bool):
        return "oui" if v else "non"
    if isinstance(v, (list, dict)):
        return v
    return str(v)


def _etat(obj, ignores):
    etat = {}
    for f in obj._meta.concrete_fields:
        if f.primary_key or f.name in ignores:
            continue
        if f.is_relation:
            rel_id = getattr(obj, f.attname)
            if rel_id is None:
                etat[f.name] = None
            else:
                try:
                    etat[f.name] = str(getattr(obj, f.name))
                except Exception:
                    etat[f.name] = str(rel_id)
        elif f.get_internal_type() == "DecimalField" and getattr(obj, f.attname) is not None:
            etat[f.name] = str(decimal.Decimal(getattr(obj, f.attname)).quantize(decimal.Decimal(1).scaleb(-f.decimal_places)))
        elif f.choices:
            etat[f.name] = _valeur(getattr(obj, f"get_{f.name}_display")())
        else:
            etat[f.name] = _valeur(getattr(obj, f.attname))
    return etat


def _libelles(obj):
    return {f.name: str(f.verbose_name) for f in obj._meta.concrete_fields}


def _parent(obj):
    p = obj.audit_parent() if hasattr(obj, "audit_parent") else None
    if p is None:
        return "", ""
    return p.__class__.__name__, str(p.pk)


def enregistrer(obj, action, changements=None, message="", parent=None):
    from core.models import JournalAudit

    user, origine = _qui()
    if parent is not None:
        ptype, pid = parent.__class__.__name__, str(parent.pk)
    else:
        ptype, pid = _parent(obj)
    JournalAudit.objects.create(
        utilisateur=user,
        utilisateur_libelle=(user.email if user else "système"),
        origine=origine,
        action=action,
        objet_type=obj.__class__.__name__,
        objet_id=str(obj.pk),
        objet_libelle=str(obj)[:250],
        parent_type=ptype,
        parent_id=pid,
        changements=changements or {},
        message=message[:500],
    )


def _avant(sender, instance, **kwargs):
    ignores = AUDITES[sender._meta.label]
    instance._audit_avant = None
    if instance.pk:
        ancien = sender.objects.filter(pk=instance.pk).first()
        if ancien is not None:
            instance._audit_avant = _etat(ancien, ignores)


def _apres(sender, instance, created, **kwargs):
    ignores = AUDITES[sender._meta.label]
    apres = _etat(instance, ignores)
    libelles = _libelles(instance)
    avant = getattr(instance, "_audit_avant", None)
    if created or avant is None:
        changements = {libelles[k]: [None, v] for k, v in apres.items() if v not in (None, "", [], {})}
        enregistrer(instance, "creation", changements)
        return
    changements = {libelles[k]: [avant.get(k), v] for k, v in apres.items() if avant.get(k) != v}
    if changements:
        enregistrer(instance, "modification", changements)


def _suppression(sender, instance, **kwargs):
    enregistrer(instance, "suppression", {})


def connecter():
    for label in AUDITES:
        modele = apps.get_model(label)
        uid = f"audit-{label}"
        pre_save.connect(_avant, sender=modele, dispatch_uid=uid + "-pre")
        post_save.connect(_apres, sender=modele, dispatch_uid=uid + "-post")
        post_delete.connect(_suppression, sender=modele, dispatch_uid=uid + "-del")
