"""Facturation : calculs, numérotation continue, échéances, avoirs, règlements, statuts, export comptable."""
import csv
import datetime
import io
from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.utils import timezone

from catalogue.models import Article
from core.models import Societe
from expeditions import services as exp
from facturation import services as fact
from facturation.models import Facture, date_echeance
from stock.models import MouvementStock, StockArticle
from tests.test_stock import commande_confirmee, fixer
from tiers.models import Client
from ventes.models import Commande, LigneCommande
from ventes.services import ErreurMetier, appliquer_article, confirmer, controler_ligne

AUJ = timezone.localdate()


def livree(lignes, client="Atelier Martin Précision", utilisateur=None):
    """Commande confirmée et entièrement expédiée ; lignes = [(ref, qté)]. Renvoie (commande, bl)."""
    c = Client.objects.get(raison_sociale=client)
    cmd = Commande.objects.create(client=c, adresse_livraison=c.adresse_livraison, adresse_facturation=c.adresse_facturation)
    for i, (ref, q) in enumerate(lignes, 1):
        StockArticle.objects.filter(article__ref=ref).update(physique=1000, reserve=0)
        l = LigneCommande(commande=cmd, numero=i, quantite=q)
        appliquer_article(l, Article.objects.get(ref=ref), c)
        controler_ligne(l)
        l.save()
    confirmer(cmd)
    bl = exp.creer_bl(cmd, utilisateur)
    exp.expedier(bl, utilisateur)
    return Commande.objects.get(pk=cmd.pk), bl


def facture_validee(lignes, client="Atelier Martin Précision", date=None):
    cmd, bl = livree(lignes, client)
    f = fact.creer_facture(cmd.client, [bl])
    return fact.valider(f, None, date), cmd


# --- calculs ----------------------------------------------------------------------------------------------------

def test_totaux_multi_taux_et_ligne_libre(base):
    Article.objects.filter(ref="K70013").update(taux_tva=Decimal("5.50"))
    cmd, bl = livree([("18003", 3), ("C17705", 7), ("K70013", 12)])
    f = fact.creer_facture(cmd.client, [bl])
    fact.ajouter_ligne_libre(f, "Frais de port", 1, Decimal("12.50"), Decimal("20.00"))
    f.refresh_from_db()
    # 3 × 21,80 + 7 × 6,90 + 12,50 = 126,20 à 20 % ; 12 × 0,85 = 10,20 à 5,5 %
    assert f.total_ht == Decimal("136.40")
    assert f.details_tva == [{"taux": "20.00", "base": "126.20", "tva": "25.24"}, {"taux": "5.50", "base": "10.20", "tva": "0.56"}]
    assert f.total_tva == Decimal("25.80") and f.total_ttc == Decimal("162.20")


def test_arrondi_par_ligne_puis_tva_par_taux(base):
    cmd, bl = livree([("18003", 3)])
    lc = cmd.lignes.get()
    LigneCommande.objects.filter(pk=lc.pk).update(prix_unitaire_ht=Decimal("1.1125"))
    f = fact.creer_facture(cmd.client, [bl])
    assert f.lignes.get().montant_ht == Decimal("3.34")  # 3,3375 arrondi au centime supérieur
    assert f.total_tva == Decimal("0.67") and f.total_ttc == Decimal("4.01")


def test_remise_client_reprise_de_la_commande(base):
    f, _ = facture_validee([("R17101", 10)], client="Établissements Garnier Outillage")
    assert f.lignes.get().prix_unitaire_ht == Decimal("2.48")  # 3,10 − 20 % (remise famille Réglet)


# --- numérotation et validation ---------------------------------------------------------------------------------

def test_numerotation_continue_et_chronologique(base):
    cmd1, bl1 = livree([("18003", 1)])
    cmd2, bl2 = livree([("18003", 1)])
    cmd3, bl3 = livree([("18003", 1)])
    f1 = fact.creer_facture(cmd1.client, [bl1])
    assert f1.numero is None and f1.statut == "brouillon"
    jetee = fact.creer_facture(cmd2.client, [bl2])
    fact.supprimer_brouillon(jetee)  # un brouillon supprimé ne consomme pas de numéro
    f1 = fact.valider(f1, None, AUJ - datetime.timedelta(days=2))
    f2 = fact.valider(fact.creer_facture(cmd2.client, [bl2]), None, AUJ - datetime.timedelta(days=1))
    an = AUJ.year
    assert (f1.numero, f2.numero) == (f"FA-{an}-00001", f"FA-{an}-00002")
    f3 = fact.creer_facture(cmd3.client, [bl3])
    with pytest.raises(ErreurMetier, match="chronologique"):
        fact.valider(f3, None, AUJ - datetime.timedelta(days=5))
    with pytest.raises(ErreurMetier, match="futur"):
        fact.valider(f3, None, AUJ + datetime.timedelta(days=1))


def test_document_valide_fige_et_non_modifiable(base):
    f, _ = facture_validee([("18003", 2)])
    client = f.client
    client.raison_sociale = "Nouveau nom SAS"
    client.save()
    f.refresh_from_db()
    assert f.client_raison_sociale == "Atelier Martin Précision"
    assert f.client_siren == client.siret[:9] and f.client_adresse
    for action in (lambda: fact.ajouter_ligne_libre(f, "x", 1, Decimal("1"), Decimal("20")),
                   lambda: fact.supprimer_brouillon(f), lambda: fact.valider(f)):
        with pytest.raises(ErreurMetier):
            action()


@pytest.mark.parametrize("date,jours,fdm,attendu", [
    ("2026-12-18", 30, False, "2027-01-17"),
    ("2026-12-18", 45, True, "2027-02-28"),
    ("2026-12-18", 30, True, "2027-01-31"),
    ("2026-12-18", 0, False, "2026-12-18"),
    ("2027-01-31", 60, False, "2027-04-01"),
])
def test_echeances(date, jours, fdm, attendu):
    assert date_echeance(datetime.date.fromisoformat(date), jours, fdm) == datetime.date.fromisoformat(attendu)


def test_echeance_selon_le_client(base):
    f, _ = facture_validee([("18003", 1)], client="Mécanique Rousseau SAS")  # 45 jours fin de mois
    assert f.condition_paiement == "45 jours fin de mois"
    assert f.date_echeance == date_echeance(f.date_facture, 45, True)


# --- BL et regroupement -----------------------------------------------------------------------------------------

def test_regroupement_de_bl_et_bl_facture_une_seule_fois(base):
    cmd1, bl1 = livree([("18003", 1)])
    cmd2, bl2 = livree([("C17705", 2)])
    f = fact.creer_facture(cmd1.client, [bl1, bl2])
    assert f.lignes.count() == 2 and {l.bl_numero for l in f.lignes.all()} == {bl1.numero, bl2.numero}
    with pytest.raises(ErreurMetier, match="déjà facturés"):
        fact.creer_facture(cmd1.client, [bl1])
    autre, bl3 = livree([("18003", 1)], client="Usine Delmas")
    with pytest.raises(ErreurMetier, match="même client"):
        fact.creer_facture(cmd1.client, [bl3])
    # retirer une ligne du brouillon rend son BL à nouveau facturable
    fact.supprimer_ligne(f, f.lignes.get(bl_numero=bl2.numero))
    assert fact.lignes_bl_a_facturer(cmd1.client).filter(bl=bl2).exists()


# --- statuts de commande ----------------------------------------------------------------------------------------

def test_statuts_facturee_puis_soldee(base):
    f, cmd = facture_validee([("18003", 2)])
    cmd.refresh_from_db()
    assert cmd.statut == "facturee" and cmd.lignes.get().qte_facturee == 2
    fact.enregistrer_reglement(f, AUJ, f.total_ttc, "virement", "VIR 1")
    cmd.refresh_from_db()
    assert cmd.statut == "soldee"
    fact.annuler_reglement(f.reglement, "Erreur de saisie")
    f.refresh_from_db()
    cmd.refresh_from_db()
    assert f.statut == "emise" and cmd.statut == "facturee"


def test_partiellement_facturee(base):
    cmd, bl1 = livree([("18003", 4)])
    # second BL : on recrée une commande à 2 lignes livrées en 2 BL
    c = cmd.client
    cmd2 = Commande.objects.create(client=c, adresse_livraison=c.adresse_livraison)
    for i, ref in enumerate(["18003", "C17705"], 1):
        l = LigneCommande(commande=cmd2, numero=i, quantite=2)
        appliquer_article(l, Article.objects.get(ref=ref), c)
        controler_ligne(l)
        l.save()
    confirmer(cmd2)
    bl_a = exp.creer_bl(cmd2)
    exp.modifier_quantites(bl_a, {lb.id: (2 if lb.ligne_commande.numero == 1 else 0) for lb in bl_a.lignes.all()})
    exp.expedier(bl_a)
    bl_b = exp.creer_bl(cmd2)
    exp.expedier(bl_b)
    fact.valider(fact.creer_facture(c, [bl_a]))
    cmd2.refresh_from_db()
    assert cmd2.statut == "partiellement_facturee"
    fact.valider(fact.creer_facture(c, [bl_b]))
    cmd2.refresh_from_db()
    assert cmd2.statut == "facturee"


# --- avoirs -----------------------------------------------------------------------------------------------------

def test_avoir_partiel_avec_retour_en_stock(base):
    f, cmd = facture_validee([("18003", 5), ("C17705", 2)])
    l18003 = f.lignes.get(ref="18003")
    physique = StockArticle.objects.get(article__ref="18003").physique
    a = fact.creer_avoir(f, {l18003.id: 2}, "Retour de 2 pièces non conformes", remise_en_stock=True)
    assert a.type == "avoir" and a.total_ht == Decimal("43.60") and a.numero is None
    a = fact.valider(a)
    assert a.numero == f"AV-{AUJ.year}-00001" and a.date_echeance == a.date_facture
    assert "Avoir sur la facture" in a.references
    assert StockArticle.objects.get(article__ref="18003").physique == physique + 2
    assert MouvementStock.objects.filter(type="retour", document=a.numero, quantite=2).exists()
    # on ne peut pas créditer plus que facturé
    with pytest.raises(ErreurMetier, match="au plus 3"):
        fact.creer_avoir(f, {l18003.id: 4}, "Trop")
    with pytest.raises(ErreurMetier, match="motif"):
        fact.creer_avoir(f, {l18003.id: 1}, "")


def test_avoir_geste_commercial_plafonne(base):
    f, _ = facture_validee([("18003", 1)])  # 21,80 HT, 26,16 TTC
    a = fact.creer_avoir(f, {}, "Geste", geste=("Remise", Decimal("30.00"), Decimal("20.00")))
    with pytest.raises(ErreurMetier, match="dépasserait"):
        fact.valider(a)


def test_avoir_sur_brouillon_refuse(base):
    cmd, bl = livree([("18003", 1)])
    f = fact.creer_facture(cmd.client, [bl])
    with pytest.raises(ErreurMetier):
        fact.creer_avoir(f, {}, "x", geste=("Remise", Decimal("1"), Decimal("20")))


# --- règlements -------------------------------------------------------------------------------------------------

def test_reglement_pour_le_montant_exact(base):
    f, _ = facture_validee([("18003", 2)])
    with pytest.raises(ErreurMetier, match="montant attendu"):
        fact.enregistrer_reglement(f, AUJ, f.total_ttc - 1, "cheque")
    with pytest.raises(ErreurMetier, match="précéder"):
        fact.enregistrer_reglement(f, f.date_facture - datetime.timedelta(days=1), f.total_ttc, "cheque")
    fact.enregistrer_reglement(f, AUJ, f.total_ttc, "cheque", "CHQ 123")
    f.refresh_from_db()
    assert f.statut == "reglee"
    with pytest.raises(ErreurMetier):
        fact.enregistrer_reglement(f, AUJ, f.total_ttc, "cheque")


def test_retard(base):
    f, _ = facture_validee([("18003", 1)], client="Garage Technic 38")  # comptant à réception
    Facture.objects.filter(pk=f.pk).update(date_facture=AUJ - datetime.timedelta(days=12), date_echeance=AUJ - datetime.timedelta(days=12))
    f.refresh_from_db()
    assert f.en_retard and f.jours_retard == 12


# --- export comptable -------------------------------------------------------------------------------------------

def lire_csv(contenu):
    texte = contenu.decode("utf-8")
    assert texte.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(texte.lstrip("\ufeff")), delimiter=";"))


def montant(v):
    return Decimal(v.replace(",", ".")) if v else Decimal("0")


def test_export_ventes_equilibre_et_avoir_en_sens_inverse(base):
    f, _ = facture_validee([("18003", 5), ("C17705", 2)])
    a = fact.valider(fact.creer_avoir(f, {f.lignes.get(ref="18003").id: 1}, "Retour"))
    exp_, contenu = fact.exporter("ventes", AUJ - datetime.timedelta(days=1), AUJ)
    lignes = lire_csv(contenu)
    assert list(lignes[0].keys()) == fact.COLONNES_EXPORT
    assert sum(montant(l["debit"]) for l in lignes) == sum(montant(l["credit"]) for l in lignes) == exp_.total_debit
    s = Societe.get()
    client_f = next(l for l in lignes if l["piece"] == f.numero and l["compte"] == s.compte_clients)
    assert (montant(client_f["debit"]), client_f["compte_auxiliaire"]) == (f.total_ttc, f.client_code)
    tva_f = next(l for l in lignes if l["piece"] == f.numero and l["compte"] == s.compte_tva_20)
    assert montant(tva_f["credit"]) == f.total_tva
    client_a = next(l for l in lignes if l["piece"] == a.numero and l["compte"] == s.compte_clients)
    assert montant(client_a["credit"]) == a.total_ttc and client_a["debit"] == ""
    assert "," in client_f["debit"]  # virgule décimale
    # pièces marquées : un nouvel export sans réédition est vide
    with pytest.raises(ErreurMetier, match="Aucune pièce"):
        fact.exporter("ventes", AUJ - datetime.timedelta(days=1), AUJ)
    _, contenu2 = fact.exporter("ventes", AUJ - datetime.timedelta(days=1), AUJ, deja_exportes=True)
    assert len(lire_csv(contenu2)) == len(lignes)


def test_export_reglements(base):
    f, _ = facture_validee([("18003", 2)])
    fact.enregistrer_reglement(f, AUJ, f.total_ttc, "virement", "VIR")
    _, contenu = fact.exporter("reglements", AUJ, AUJ)
    lignes = lire_csv(contenu)
    s = Societe.get()
    banque = next(l for l in lignes if l["compte"] == s.compte_banque)
    client = next(l for l in lignes if l["compte"] == s.compte_clients)
    assert montant(banque["debit"]) == montant(client["credit"]) == f.total_ttc
    f.reglement.refresh_from_db()
    with pytest.raises(ErreurMetier, match="exporté"):
        fact.annuler_reglement(f.reglement, "erreur")


# --- PDF et mentions légales ------------------------------------------------------------------------------------

def test_mentions_legales_facture(base):
    from core.demo import creer_parametres
    creer_parametres()
    f, cmd = facture_validee([("18003", 2)], client="Mécanique Rousseau SAS")
    html = render_to_string("pdf/facture.html", {"f": f, "lignes": f.lignes_triees(), "societe": Societe.get(), "brouillon": False})
    s = Societe.get()
    for attendu in [f.numero, "Facture", s.siret, s.tva_intra, s.rcs, "au capital de", "Échéance", f.date_echeance.strftime("%d/%m/%Y"),
                    "45 jours fin de mois", "BCE majoré de 10 points", "40 €", "escompte pour paiement anticipé", "SIREN", f.client_siren,
                    "livraison de biens", "Taux TVA", "Net à payer TTC", s.iban, cmd.numero]:
        assert attendu in html, attendu


# --- avoirs et règlements : imputation, crédit client -------------------------------------------------------------

def _exports_equilibres_et_compte_client(client_code):
    """Exporte ventes + banque, vérifie l'équilibre de chaque journal et renvoie le solde du compte client (débit − crédit)."""
    s = Societe.get()
    solde = Decimal("0")
    for journal in ("ventes", "reglements"):
        try:
            _, contenu = fact.exporter(journal, AUJ - datetime.timedelta(days=60), AUJ, deja_exportes=True)
        except ErreurMetier:
            continue  # aucun règlement
        lignes = lire_csv(contenu)
        assert sum(montant(l["debit"]) for l in lignes) == sum(montant(l["credit"]) for l in lignes), journal
        for l in lignes:
            if l["compte"] == s.compte_clients and l["compte_auxiliaire"] == client_code:
                solde += montant(l["debit"]) - montant(l["credit"])
    return solde


def test_facture_avoir_partiel_puis_reglement_du_reste(base):
    f, cmd = facture_validee([("18003", 5)])  # 109,00 HT · 130,80 TTC
    a = fact.valider(fact.creer_avoir(f, {f.lignes.get().id: 2}, "Retour de 2 pièces"))  # 43,60 HT · 52,32 TTC
    f.refresh_from_db()
    assert a.impute and a.statut == "reglee" and a.libelle_statut == "Imputé sur la facture"
    assert f.statut == "emise" and f.avoirs_imputes_ttc == Decimal("52.32") and f.reste_a_payer == Decimal("78.48")
    with pytest.raises(ErreurMetier, match="78.48"):
        fact.enregistrer_reglement(f, AUJ, f.total_ttc, "virement")
    fact.enregistrer_reglement(f, AUJ, Decimal("78.48"), "virement", "VIR")
    f.refresh_from_db()
    cmd.refresh_from_db()
    assert f.statut == "reglee" and f.reste_a_payer == 0 and cmd.statut == "soldee"
    assert _exports_equilibres_et_compte_client(f.client_code) == 0
    # l'export mentionne la facture rectifiée par l'avoir
    _, contenu = fact.exporter("ventes", AUJ, AUJ, deja_exportes=True)
    libelles = {l["libelle"] for l in lire_csv(contenu) if l["piece"] == a.numero}
    assert all(f"sur {f.numero} du {f.date_facture:%d/%m/%Y}" in lib for lib in libelles)


def test_avoir_total_sur_facture_non_reglee(base):
    f, cmd = facture_validee([("18003", 2), ("C17705", 3)])
    a = fact.valider(fact.creer_avoir(f, {l.id: l.quantite for l in f.lignes.all()}, "Commande annulée par le client"))
    f.refresh_from_db()
    cmd.refresh_from_db()
    assert a.total_ttc == f.total_ttc and a.impute
    assert f.statut == "reglee" and f.libelle_statut == "Soldée par avoir" and not hasattr(f, "reglement")
    assert cmd.statut == "soldee"
    with pytest.raises(ErreurMetier):
        fact.enregistrer_reglement(f, AUJ, Decimal("0"), "virement")
    from facturation.views import soldes_clients
    assert soldes_clients().get(f.client) is None  # plus rien dû, aucun crédit
    assert _exports_equilibres_et_compte_client(f.client_code) == 0


def test_avoir_apres_reglement_credit_client(base):
    f, _ = facture_validee([("18003", 5)])
    fact.enregistrer_reglement(f, AUJ, f.total_ttc, "cheque", "CHQ 1")
    a = fact.valider(fact.creer_avoir(f, {f.lignes.get().id: 1}, "Pièce défectueuse"))  # 26,16 TTC
    f.refresh_from_db()
    assert f.statut == "reglee" and not a.impute
    assert a.statut == "emise" and a.libelle_statut == "Avoir à rembourser" and a.reste_a_payer == Decimal("26.16")
    from facturation.views import soldes_clients
    solde = soldes_clients()[f.client]
    assert (solde["du"], solde["credit"], solde["solde"]) == (Decimal("0"), Decimal("26.16"), Decimal("-26.16"))
    # crédit visible dans le compte client tant qu'il n'est pas remboursé
    assert _exports_equilibres_et_compte_client(f.client_code) == Decimal("-26.16")
    fact.enregistrer_reglement(a, AUJ, Decimal("26.16"), "virement", "Remboursement")
    a.refresh_from_db()
    assert a.statut == "reglee" and a.libelle_statut == "Remboursé"
    assert _exports_equilibres_et_compte_client(f.client_code) == 0


def test_annuler_reglement_reimpute_les_avoirs(base):
    f, _ = facture_validee([("18003", 5)])
    fact.enregistrer_reglement(f, AUJ, f.total_ttc, "cheque", "CHQ 2")
    a = fact.valider(fact.creer_avoir(f, {f.lignes.get().id: 1}, "Pièce défectueuse"))
    f.refresh_from_db()
    fact.annuler_reglement(f.reglement, "Chèque impayé")
    f.refresh_from_db()
    a.refresh_from_db()
    assert a.impute and a.statut == "reglee" and f.reste_a_payer == f.total_ttc - a.total_ttc


def test_explication_echeance(base):
    from facturation.models import explication_echeance
    assert explication_echeance(datetime.date(2026, 12, 18), 45, True, "45 jours fin de mois") == \
        "45 jours fin de mois : 18/12 + 45 j = 01/02, fin de mois = 28/02"
    assert explication_echeance(datetime.date(2026, 12, 18), 30, False, "30 jours date de facture") == \
        "30 jours date de facture : 18/12 + 30 j = 17/01"
    f, _ = facture_validee([("18003", 1)], client="Mécanique Rousseau SAS")
    assert f.explication_echeance.startswith("45 jours fin de mois : ")


def test_pdf_avoir_mentionne_la_facture_rectifiee(base):
    f, _ = facture_validee([("18003", 2)])
    a = fact.valider(fact.creer_avoir(f, {f.lignes.get().id: 1}, "Retour"))
    html = render_to_string("pdf/facture.html", {"f": a, "lignes": a.lignes_triees(), "societe": Societe.get(), "brouillon": False})
    assert f"Rectifie la facture <strong>N° {f.numero}</strong>" in html and f.date_facture.strftime("%d/%m/%Y") in html
