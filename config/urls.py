from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import path, re_path
from django.views.static import serve

from catalogue import views as catalogue
from core import views as core
from imports import views as imports
from tiers import views as tiers
from ventes import views as ventes

urlpatterns = [
    path("connexion/", core.connexion, name="login"),
    path("deconnexion/", auth_views.LogoutView.as_view(), name="logout"),
    path("", core.tableau_de_bord, name="tableau_de_bord"),

    # Articles
    path("articles/", catalogue.liste, name="articles"),
    path("articles/nouveau/", catalogue.creer, name="article_creer"),
    path("articles/<int:pk>/", catalogue.fiche, name="article"),
    path("articles/import/", catalogue.import_catalogue, name="import_catalogue"),
    path("articles/import/<int:pk>/", catalogue.import_catalogue_apercu, name="import_catalogue_apercu"),
    path("articles/familles/", catalogue.familles, name="familles"),
    path("articles/familles/<int:pk>/", catalogue.familles, name="famille"),

    # Clients et fournisseurs
    path("clients/", tiers.liste, name="clients"),
    path("clients/nouveau/", tiers.creer, name="client_creer"),
    path("clients/<int:pk>/", tiers.fiche, name="client"),
    path("clients/<int:pk>/<str:type_>/nouveau/", tiers.enfant, name="client_enfant_creer"),
    path("clients/<int:pk>/<str:type_>/<int:enfant_pk>/", tiers.enfant, name="client_enfant"),
    path("fournisseurs/", tiers.fournisseurs, name="fournisseurs"),
    path("fournisseurs/nouveau/", tiers.fournisseur_form, name="fournisseur_creer"),
    path("fournisseurs/<int:pk>/", tiers.fournisseur_form, name="fournisseur"),

    # Commandes
    path("commandes/", ventes.liste, name="commandes"),
    path("commandes/nouvelle/", ventes.creer, name="commande_creer"),
    path("commandes/<int:pk>/", ventes.fiche, name="commande"),
    path("commandes/<int:pk>/ar.pdf", ventes.accuse_reception, name="commande_ar"),
    path("commandes/<int:pk>/client/", ventes.commande_client, name="commande_client"),
    path("commandes/<int:pk>/action/<str:action>/", ventes.action, name="commande_action"),
    path("commandes/<int:pk>/lignes/ajouter/", ventes.ligne_ajouter, name="ligne_ajouter"),
    path("commandes/<int:pk>/lignes/<int:lpk>/", ventes.ligne_vue, name="ligne"),
    path("commandes/<int:pk>/lignes/<int:lpk>/modifier/", ventes.ligne_modifier, name="ligne_modifier"),
    path("commandes/<int:pk>/lignes/<int:lpk>/arrondir/", ventes.ligne_arrondir, name="ligne_arrondir"),
    path("commandes/<int:pk>/lignes/<int:lpk>/supprimer/", ventes.ligne_supprimer, name="ligne_supprimer"),

    # Import Ordo
    path("imports/", imports.accueil, name="imports"),
    path("imports/historique/", imports.historique, name="imports_historique"),
    path("imports/exemples/<str:nom>/", imports.telecharger_exemple, name="exemple_telecharger"),
    path("imports/exemples/<str:nom>/importer/", imports.importer_exemple, name="exemple_importer"),
    path("imports/lots/<int:pk>/", imports.lot, name="lot"),
    path("imports/lots/<int:pk>/fichier/", imports.fichier_lot, name="lot_fichier"),
    path("imports/lots/<int:pk>/valider/", imports.valider, name="lot_valider"),
    path("imports/lots/<int:pk>/forcer/<int:indice>/", imports.forcer, name="lot_forcer"),

    # API REST
    path("api/", imports.api_doc, name="api_doc"),
    path("api/v1/imports/", imports.api_imports, name="api_imports"),
    path("api/v1/imports/<int:pk>/", imports.api_lot, name="api_lot"),

    # Administration
    path("administration/utilisateurs/", core.utilisateurs, name="utilisateurs"),
    path("administration/utilisateurs/nouveau/", core.utilisateur_form, name="utilisateur_creer"),
    path("administration/utilisateurs/<int:pk>/", core.utilisateur_form, name="utilisateur"),
    path("administration/droits/", core.droits, name="droits"),
    path("administration/societe/", core.societe, name="societe"),
    path("administration/conditions/", core.conditions, name="conditions"),
    path("administration/conditions/<int:pk>/", core.conditions, name="condition"),
    path("administration/jetons-api/", core.jetons_api, name="jetons_api"),
    path("journal/", core.journal, name="journal"),

    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]
