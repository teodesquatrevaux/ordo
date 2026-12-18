"""Parcours des écrans par rôle, actions principales de l'écran de contrôle et API REST."""
import time

import pytest
from django.urls import reverse
from django.utils import timezone

from catalogue.models import Article
from core.demo import JETON_API_DEMO
from core.models import JournalAudit
from imports.models import LotImport
from tiers.models import AliasArticleClient, Client, NomAlternatifClient
from ventes.models import Commande


@pytest.fixture
def demo_complete(base):
    from core.audit import contexte_audit
    from core.models import Utilisateur
    adv = Utilisateur.objects.get(email="adv@demo.test")
    base.creer_activite(jours=12)
    base.creer_etat_du_jour()
    return base


def connecter(client, email):
    assert client.login(username=email, password="demo2026")
    return client


def pages():
    cmd = Commande.objects.filter(client__isnull=False).first()
    lot = LotImport.objects.first()
    c = Client.objects.first()
    a = Article.objects.first()
    from expeditions.models import BonLivraison
    bl = BonLivraison.objects.first()
    from facturation.models import Facture
    fa = Facture.objects.filter(type="facture").exclude(statut="brouillon").first()
    from achats.models import CommandeFournisseur
    cfo = CommandeFournisseur.objects.first()
    return {
        "/": "tous", "/commandes/": "voir_commandes", f"/commandes/{cmd.pk}/": "voir_commandes", "/commandes/nouvelle/": "gerer_commandes",
        f"/commandes/{cmd.pk}/ar.pdf": "voir_commandes",
        "/imports/": "importer_ordo", "/imports/historique/": "importer_ordo|voir_commandes", f"/imports/lots/{lot.pk}/": "importer_ordo|voir_commandes",
        "/articles/": "voir_articles", f"/articles/{a.pk}/": "voir_articles", "/articles/nouveau/": "gerer_articles",
        "/articles/import/": "importer_catalogue", "/articles/familles/": "voir_articles",
        "/clients/": "voir_clients", f"/clients/{c.pk}/": "voir_clients", "/clients/nouveau/": "gerer_clients",
        **{f"/clients/{c.pk}/?onglet={o}": "voir_clients" for o in ["adresses", "contacts", "remises", "alias", "noms", "commandes", "historique"]},
        f"/clients/{c.pk}/remise/nouveau/": "gerer_clients", f"/clients/{c.pk}/alias/nouveau/": "gerer_clients",
        "/fournisseurs/": "voir_articles|voir_achats",
        "/stock/": "voir_stock", "/stock/mouvements/": "voir_stock", f"/stock/articles/{a.pk}/": "voir_stock",
        "/expeditions/": "gerer_expeditions|voir_commandes", "/expeditions/reliquats/": "gerer_expeditions|voir_commandes",
        "/expeditions/bl/": "gerer_expeditions|voir_commandes", f"/expeditions/bl/{bl.pk}/": "gerer_expeditions|voir_commandes",
        f"/expeditions/bl/{bl.pk}/pdf/": "gerer_expeditions|voir_commandes",
        "/api/": "importer_ordo|administrer",
        "/facturation/a-facturer/": "voir_factures", "/facturation/": "voir_factures", f"/facturation/{fa.pk}/": "voir_factures",
        f"/facturation/{fa.pk}/pdf/": "voir_factures", f"/facturation/{fa.pk}/avoir/": "gerer_factures",
        "/facturation/impayes/": "voir_factures",
        "/achats/": "voir_achats", "/achats/propositions/": "voir_achats", "/achats/receptions/": "voir_achats",
        "/achats/nouvelle/": "gerer_achats", f"/achats/{cfo.pk}/": "voir_achats", f"/achats/{cfo.pk}/pdf/": "voir_achats", "/facturation/reglements/": "voir_factures", "/facturation/export/": "gerer_factures",
        "/administration/utilisateurs/": "administrer", "/administration/droits/": "administrer", "/administration/societe/": "administrer",
        "/administration/conditions/": "administrer", "/administration/jetons-api/": "administrer", "/journal/": "voir_audit",
    }


@pytest.mark.parametrize("email", ["admin@demo.test", "adv@demo.test", "magasin@demo.test", "compta@demo.test"])
def test_ecrans_par_role(client, demo_complete, email):
    from core.models import Utilisateur
    u = Utilisateur.objects.get(email=email)
    connecter(client, email)
    for url, droit in pages().items():
        r = client.get(url)
        autorise = droit == "tous" or any(u.has_perm(f"core.{d}") for d in droit.split("|"))
        attendu = 200 if autorise else 403
        assert r.status_code == attendu, f"{email} {url} -> {r.status_code}"


def test_non_connecte_redirige(client, base):
    r = client.get("/commandes/")
    assert r.status_code == 302 and "/connexion/" in r["Location"]


def test_ar_pdf(client, demo_complete):
    connecter(client, "adv@demo.test")
    cmd = Commande.objects.filter(statut="confirmee").first()
    r = client.get(f"/commandes/{cmd.pk}/ar.pdf")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf" and r.content[:4] == b"%PDF"


def test_parcours_controle_import(client, base, fichier):
    """Import écran -> correction de ligne avec « retenir » -> arrondi -> choix du client -> validation."""
    connecter(client, "adv@demo.test")
    r = client.post("/imports/exemples/03_reference_inconnue.csv/importer/")
    lot = LotImport.objects.latest("id")
    assert r.status_code == 302 and r["Location"] == f"/imports/lots/{lot.pk}/"
    page = client.get(f"/imports/lots/{lot.pk}/").content.decode()
    assert "Référence inconnue" in page and "a-verifier" in page
    cmd = lot.commandes.get()
    ligne = cmd.lignes.get(ref_recue="15405SS")
    # formulaire de correction avec suggestion préremplie
    r = client.get(f"/commandes/{cmd.pk}/lignes/{ligne.pk}/modifier/?article=15405S", HTTP_HX_REQUEST="true")
    assert "15405S" in r.content.decode() and "Retenir pour ce client" in r.content.decode()
    r = client.post(f"/commandes/{cmd.pk}/lignes/{ligne.pk}/modifier/", {"article_ref": "15405S — Pied", "quantite": "2", "prix_unitaire_ht": "29,50", "retenir": "on"},
                    HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL=f"http://testserver/imports/lots/{lot.pk}/")
    assert r.status_code == 200 and 'hx-swap-oob="true"' in r.content.decode()
    assert AliasArticleClient.objects.filter(client=cmd.client, ref_client="15405SS").exists()
    # les deux autres lignes : 99999 supprimée, 46920O corrigée
    l99 = cmd.lignes.get(ref_recue="99999")
    client.post(f"/commandes/{cmd.pk}/lignes/{l99.pk}/supprimer/", HTTP_HX_REQUEST="true")
    l46 = cmd.lignes.get(ref_recue="46920O")
    client.post(f"/commandes/{cmd.pk}/lignes/{l46.pk}/modifier/", {"article_ref": "469200", "quantite": "1", "prix_unitaire_ht": ""}, HTTP_HX_REQUEST="true")
    cmd.refresh_from_db()
    assert cmd.nb_a_verifier == 0
    r = client.post(f"/imports/lots/{lot.pk}/valider/")
    cmd.refresh_from_db()
    lot.refresh_from_db()
    assert cmd.statut == "confirmee" and lot.statut == "valide"


def test_arrondi_conditionnement_ecran(client, base):
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/04_conditionnement.csv/importer/")
    lot = LotImport.objects.latest("id")
    page = client.get(f"/imports/lots/{lot.pk}/").content.decode()
    assert "Arrondir : 2 → 10 pièces, 1 lot de 10" in page
    ligne = lot.commandes.get().lignes.get(ref_recue="R17101")
    r = client.post(f"/commandes/{ligne.commande_id}/lignes/{ligne.pk}/arrondir/", HTTP_HX_REQUEST="true")
    ligne.refresh_from_db()
    assert ligne.quantite == 10 and not ligne.a_verifier


def test_ecart_prix_affiche_les_deux_prix(client, base):
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/06_ecart_prix.csv/importer/")
    page = client.get(f"/imports/lots/{LotImport.objects.latest('id').pk}/").content.decode()
    assert "commande 32,50 | tarif 34,20" in page


def test_client_inconnu_ecran_choisir_et_creer(client, base):
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/02_client_inconnu.csv/importer/")
    lot = LotImport.objects.latest("id")
    cmd = lot.commandes.get()
    page = client.get(f"/imports/lots/{lot.pk}/").content.decode()
    assert "Client inconnu" in page and "Atelier Martin Précision" in page and "Créer ce client" in page
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    # radio de suggestion cochée + liste déroulante laissée vide (même nom de champ)
    client.post(f"/commandes/{cmd.pk}/client/", {"client": [martin.pk, ""], "retenir_nom": "1", "suivant": f"/imports/lots/{lot.pk}/"})
    cmd.refresh_from_db()
    assert cmd.client == martin and NomAlternatifClient.objects.filter(libelle="Ateliers Martin Precision").exists()
    # création d'un client depuis l'écran de contrôle, rattaché à la commande
    from imports.services import importer
    from imports.lecture import COLONNES
    contenu = ("\ufeff" + ";".join(COLONNES) + "\r\nZ-1;Forges du Plateau Neuf;2026-12-18;;1;18003;x;5;21,80\r\n").encode()
    lot2 = importer(contenu, "z.csv")
    cmd2 = lot2.commandes.get()
    r = client.post("/clients/nouveau/", {"raison_sociale": "Forges du Plateau Neuf", "categorie": "industriel", "actif": "on",
                                          "rattacher_commande": cmd2.pk, "suivant": f"/imports/lots/{lot2.pk}/"})
    assert r.status_code == 302
    cmd2.refresh_from_db()
    assert cmd2.client.raison_sociale == "Forges du Plateau Neuf"


def test_forcer_doublon_reserve_adv_admin(client, base):
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/01_commande_propre.csv/importer/")
    client.post("/imports/exemples/07_doublon.csv/importer/")
    lot = LotImport.objects.latest("id")
    assert lot.nb_doublons == 1
    client.logout()
    connecter(client, "magasin@demo.test")
    assert client.post(f"/imports/lots/{lot.pk}/forcer/0/").status_code == 403
    client.logout()
    connecter(client, "adv@demo.test")
    assert "Forcer la création" in client.get(f"/imports/lots/{lot.pk}/").content.decode()
    client.post(f"/imports/lots/{lot.pk}/forcer/0/")
    assert Commande.objects.filter(ref_client="260311").count() == 2
    assert JournalAudit.objects.filter(message__contains="forcée").exists()


# --- API --------------------------------------------------------------------------------------------------------

def test_api_import_multipart(client, base, fichier):
    from django.core.files.uploadedfile import SimpleUploadedFile
    debut = time.monotonic()
    r = client.post("/api/v1/imports/", {"fichier": SimpleUploadedFile("03.csv", fichier("03_reference_inconnue.csv"), "text/csv")},
                    HTTP_AUTHORIZATION=f"Token {JETON_API_DEMO}")
    assert time.monotonic() - debut < 2
    assert r.status_code == 201, r.content
    d = r.json()
    assert d["nb_commandes"] == 1 and d["nb_lignes_a_verifier"] == 3
    assert d["commandes"][0]["client_reconnu"] is True
    assert {a["reference"] for a in d["commandes"][0]["anomalies"]} == {"15405SS", "99999", "46920O"}
    cmd = Commande.objects.get(numero=d["commandes"][0]["numero"])
    assert cmd.origine == "ordo_api"
    e = JournalAudit.objects.filter(objet_type="Commande", objet_id=str(cmd.pk), action="creation").get()
    assert e.origine == "API Ordo" and e.utilisateur_libelle == "ordo-api@demo.test"
    r2 = client.get(f"/api/v1/imports/{d['id']}/", HTTP_AUTHORIZATION=f"Token {JETON_API_DEMO}")
    assert r2.status_code == 200 and r2.json()["lot"] == d["lot"]


def test_api_import_corps_brut(client, base, fichier):
    r = client.post("/api/v1/imports/?nom_fichier=08.csv", data=fichier("08_deux_commandes.csv"), content_type="text/csv",
                    HTTP_AUTHORIZATION=f"Token {JETON_API_DEMO}")
    assert r.status_code == 201 and r.json()["nb_commandes"] == 2 and r.json()["fichier"] == "08.csv"


def test_api_fichier_illisible_et_authentification(client, base):
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = client.post("/api/v1/imports/", {"fichier": SimpleUploadedFile("x.csv", b"a,b\n1,2\n")}, HTTP_AUTHORIZATION=f"Token {JETON_API_DEMO}")
    assert r.status_code == 422 and r.json()["statut"] == "rejete"
    assert client.post("/api/v1/imports/", {}).status_code in (401, 403)
    assert client.post("/api/v1/imports/", {}, HTTP_AUTHORIZATION="Token faux").status_code == 401


def _champ(html, action, nom):
    """Valeur d'un champ caché du formulaire dont l'action est donnée (comme l'enverrait le navigateur)."""
    import html as h
    import re
    bloc = re.search(r'<form[^>]*action="' + re.escape(action) + r'".*?</form>', html, re.S).group(0)
    return h.unescape(re.search(r'name="' + nom + r'" value="([^"]*)"', bloc).group(1))


def test_rattacher_client_depuis_ecran_du_lot(client, base):
    """Reproduit le navigateur : le formulaire « Rattacher » de l'écran du lot renvoie sur l'écran du lot."""
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/02_client_inconnu.csv/importer/")
    lot = LotImport.objects.latest("id")
    cmd = lot.commandes.get()
    html = client.get(f"/imports/lots/{lot.pk}/").content.decode()
    action = f"/commandes/{cmd.pk}/client/"
    suivant = _champ(html, action, "suivant")
    assert suivant == f"/imports/lots/{lot.pk}/#commande-{cmd.pk}"
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    r = client.post(action, {"client": [martin.pk, ""], "retenir_nom": "1", "suivant": suivant})
    assert r.status_code == 302 and r["Location"] == suivant
    # le lien « Créer ce client » renvoie aussi sur l'écran du lot
    import re
    lien = re.search(r'href="(/clients/nouveau/\?[^"]*)"', client.get(f"/imports/lots/{lot.pk}/").content.decode())
    assert lien is None  # client rattaché : plus de bloc « client inconnu »


def test_lien_creer_client_depuis_le_lot(client, base):
    import html as h
    import re
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/02_client_inconnu.csv/importer/")
    lot = LotImport.objects.latest("id")
    page = client.get(f"/imports/lots/{lot.pk}/").content.decode()
    lien = h.unescape(re.search(r'href="(/clients/nouveau/\?[^"]*)"', page).group(1))
    assert f"suivant=/imports/lots/{lot.pk}/" in lien.replace("%2F", "/")
    # les formulaires de validation et d'ajout de ligne pointent aussi sur l'écran du lot
    cmd = lot.commandes.get()
    assert _champ(page, f"/commandes/{cmd.pk}/action/confirmer/", "suivant").startswith(f"/imports/lots/{lot.pk}/")
    assert _champ(page, f"/commandes/{cmd.pk}/lignes/ajouter/", "suivant").startswith(f"/imports/lots/{lot.pk}/")


def test_suivant_ancre_seule_refusee(client, base):
    connecter(client, "adv@demo.test")
    client.post("/imports/exemples/02_client_inconnu.csv/importer/")
    cmd = LotImport.objects.latest("id").commandes.get()
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    for mauvais in ["#commande-26", "https://exemple.invalid/", "//exemple.invalid/x"]:
        r = client.post(f"/commandes/{cmd.pk}/action/brouillon/", {"suivant": mauvais})
        assert r.status_code == 302 and r["Location"] == f"/commandes/{cmd.pk}/"
    r = client.post(f"/commandes/{cmd.pk}/client/", {"client": martin.pk, "suivant": "#commande-26"})
    assert r.status_code == 302 and r["Location"] == f"/commandes/{cmd.pk}/"


def test_api_lignes_mal_formees_422(client, base):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from imports.lecture import COLONNES
    contenu = ("\ufeff" + ";".join(COLONNES) + "\r\n260311,Atelier,2026-12-14,,1,18003,Pied,5,21.80\r\n").encode()
    r = client.post("/api/v1/imports/", {"fichier": SimpleUploadedFile("x.csv", contenu)}, HTTP_AUTHORIZATION=f"Token {JETON_API_DEMO}")
    assert r.status_code == 422 and r.json()["statut"] == "rejete" and Commande.objects.count() == 0



def test_parcours_expedition_ecran(client, demo_complete):
    """Magasin : préparer un BL depuis « À expédier », ajuster, valider, PDF ; ADV ne peut pas valider."""
    from expeditions.models import BonLivraison
    cmd = Commande.objects.filter(statut="confirmee").first()
    connecter(client, "adv@demo.test")
    assert client.post(f"/expeditions/commandes/{cmd.pk}/bl/").status_code == 403
    client.logout()
    connecter(client, "magasin@demo.test")
    assert "Préparer le BL" in client.get("/expeditions/").content.decode()
    r = client.post(f"/expeditions/commandes/{cmd.pk}/bl/")
    bl = BonLivraison.objects.get(commande=cmd, statut="preparation")
    assert r["Location"] == f"/expeditions/bl/{bl.pk}/"
    donnees = {f"q-{l.pk}": l.quantite for l in bl.lignes.all()}
    donnees.update({"action": "expedier", "transporteur": "Messagerie", "nb_colis": "2", "poids_kg": "3,5", "date_expedition": "2026-12-18"})
    client.post(f"/expeditions/bl/{bl.pk}/", donnees)
    bl.refresh_from_db()
    assert bl.statut == "expedie" and bl.nb_colis == 2 and str(bl.poids_kg) == "3.50"
    r = client.get(f"/expeditions/bl/{bl.pk}/pdf/")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def test_mouvement_stock_ecran(client, demo_complete):
    a = Article.objects.get(ref="15600")
    connecter(client, "adv@demo.test")
    client.post(f"/stock/articles/{a.pk}/", {"action": "entree", "quantite": "5"})
    physique = a.stock.physique
    a.stock.refresh_from_db()
    assert a.stock.physique == physique  # ADV : consultation seulement
    client.logout()
    connecter(client, "magasin@demo.test")
    client.post(f"/stock/articles/{a.pk}/", {"action": "entree", "quantite": "5", "motif": "Retour client"})
    a.stock.refresh_from_db()
    assert a.stock.physique == physique + 5



def test_retards_sur_le_tableau_de_bord_adv(client, demo_complete):
    connecter(client, "adv@demo.test")
    page = client.get("/").content.decode()
    assert "Commandes en retard de livraison" in page
    en_retard = [c for c in Commande.objects.filter(statut__in=["confirmee", "partiellement_expediee", "en_preparation"])
                 .order_by("date_livraison") if c.date_livraison and c.date_livraison < timezone.localdate() and c.reste_a_livrer]
    assert en_retard and en_retard[0].numero in page



def test_parcours_facturation_ecran(client, demo_complete):
    """Compta : facturer le BL restant, valider, PDF, régler ; export CSV ; ADV en lecture seule."""
    from facturation.models import Facture
    from facturation.services import lignes_bl_a_facturer
    lbl = lignes_bl_a_facturer().first()
    assert lbl is not None  # la livraison partielle de démo reste à facturer
    connecter(client, "adv@demo.test")
    assert client.post("/facturation/creer/", {"client": lbl.bl.commande.client_id, "bl": lbl.bl_id}).status_code == 403
    client.logout()
    connecter(client, "compta@demo.test")
    assert lbl.bl.numero in client.get("/facturation/a-facturer/").content.decode()
    r = client.post("/facturation/creer/", {"client": lbl.bl.commande.client_id, "bl": lbl.bl_id})
    f = Facture.objects.get(lignes__ligne_bl=lbl)
    assert r["Location"] == f"/facturation/{f.pk}/"
    client.post(f"/facturation/{f.pk}/", {"action": "valider", "date": str(timezone.localdate())})
    f.refresh_from_db()
    assert f.numero and f.statut == "emise"
    assert client.get(f"/facturation/{f.pk}/pdf/").content[:4] == b"%PDF"
    client.post(f"/facturation/{f.pk}/", {"action": "reglement", "date": str(timezone.localdate()), "montant": str(f.total_ttc).replace(".", ","), "mode": "cheque"})
    f.refresh_from_db()
    assert f.statut == "reglee"
    r = client.post("/facturation/export/", {"journal": "ventes", "du": "2026-01-01", "au": str(timezone.localdate())})
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv") and r.content.startswith("\ufeffdate;journal".encode())


def test_tableau_de_bord_compta(client, demo_complete):
    connecter(client, "compta@demo.test")
    page = client.get("/").content.decode()
    assert "Chiffre d'affaires facturé du mois" in page and "Factures en retard de paiement" in page



def test_parcours_achat_ecran(client, demo_complete):
    """Magasin : propositions -> commande fournisseur -> envoi -> réception ; compta n'y a pas accès."""
    from achats.models import CommandeFournisseur
    from tiers.models import Fournisseur
    connecter(client, "compta@demo.test")
    assert client.get("/achats/").status_code == 403
    client.logout()
    connecter(client, "magasin@demo.test")
    f = Fournisseur.objects.get(code="FOU001")
    a = Article.objects.filter(fournisseur=f, actif=True).first()
    r = client.post("/achats/propositions/", {"fournisseur": f.pk, f"q-{a.pk}": "5", f"c-{a.pk}": "1"})
    cf = CommandeFournisseur.objects.latest("id")
    assert r["Location"] == f"/achats/{cf.pk}/" and cf.statut == "brouillon"
    client.post(f"/achats/{cf.pk}/", {"action": "envoyer"})
    cf.refresh_from_db()
    assert cf.statut == "envoyee"
    physique = a.stock.physique
    client.post(f"/achats/{cf.pk}/", {"action": "recevoir", f"r-{cf.lignes.get().pk}": "5", "bl_fournisseur": "BLF-9"})
    cf.refresh_from_db()
    a.stock.refresh_from_db()
    assert cf.statut == "recue" and a.stock.physique == physique + 5
    assert client.get(f"/achats/{cf.pk}/pdf/").content[:4] == b"%PDF"


def test_tableau_de_bord_complet(client, demo_complete):
    connecter(client, "admin@demo.test")
    page = client.get("/").content.decode()
    for titre in ["Chiffre d'affaires facturé HT par semaine", "Commandes fournisseurs en retard", "Réceptions attendues",
                  "Commandes à vérifier", "Ruptures de stock", "Factures en retard de paiement", "Commandes en retard de livraison"]:
        assert titre in page, titre


def test_commandes_du_jour(client, demo_complete):
    connecter(client, "adv@demo.test")
    r = client.get("/")
    du_jour = r.context["commandes_du_jour"]
    assert du_jour.count() >= 3  # import Ordo du matin (2) + commande saisie ce matin
    assert all(c.date_commande == timezone.localdate() or c.lot_import_id for c in du_jour)
