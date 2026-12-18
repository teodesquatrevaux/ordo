"""Rôles et droits par défaut. Modifiables ensuite dans Administration > Droits par rôle."""
from django.contrib.auth.models import Group, Permission

TOUS = [
    "voir_articles", "gerer_articles", "importer_catalogue", "voir_clients", "gerer_clients",
    "voir_commandes", "gerer_commandes", "importer_ordo", "forcer_doublon", "voir_stock", "gerer_stock",
    "gerer_expeditions", "voir_achats", "gerer_achats", "voir_factures", "gerer_factures", "voir_audit", "administrer",
]

DROITS_PAR_DEFAUT = {
    "Administrateur": TOUS,
    "ADV": [
        "voir_articles", "gerer_articles", "importer_catalogue", "voir_clients", "gerer_clients",
        "voir_commandes", "gerer_commandes", "importer_ordo", "forcer_doublon", "voir_stock", "voir_factures", "voir_audit",
    ],
    "Magasin": [
        "voir_articles", "voir_clients", "voir_commandes", "voir_stock", "gerer_stock", "gerer_expeditions",
        "voir_achats", "gerer_achats",
    ],
    "Comptabilité": [
        "voir_articles", "voir_clients", "voir_commandes", "voir_factures", "gerer_factures", "voir_audit",
    ],
}


def permissions_droits():
    return Permission.objects.filter(content_type__app_label="core", content_type__model="droits")


def creer_roles(reinitialiser=False):
    perms = {p.codename: p for p in permissions_droits()}
    for nom, codes in DROITS_PAR_DEFAUT.items():
        groupe, cree = Group.objects.get_or_create(name=nom)
        if cree or reinitialiser:
            groupe.permissions.set([perms[c] for c in codes if c in perms])
