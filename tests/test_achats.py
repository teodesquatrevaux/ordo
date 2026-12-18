"""Achats : commandes fournisseurs, réceptions (entrée en stock, réallocation), à recevoir, propositions."""
import datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from achats import services as achats
from achats.models import CommandeFournisseur
from catalogue.models import Article
from core.models import JournalAudit
from stock.models import MouvementStock, StockArticle
from tests.test_stock import commande_confirmee, fixer
from tiers.models import Fournisseur
from ventes.services import ErreurMetier

AUJ = timezone.localdate()


def cf_envoyee(lignes, jours=0):
    f = Fournisseur.objects.get(code="FOU001")
    cf = achats.creer_cf(f, None, [(Article.objects.get(ref=r), q, None) for r, q in lignes])
    return achats.envoyer(cf, AUJ - datetime.timedelta(days=jours))


def test_brouillon_puis_envoi_et_a_recevoir(base):
    f = Fournisseur.objects.get(code="FOU001")
    cf = achats.creer_cf(f, None, [(Article.objects.get(ref="18003"), 20, None)])
    a = Article.objects.get(ref="18003")
    assert cf.numero.startswith("CF-") and cf.lignes.get().prix_achat_ht == a.prix_achat_ht
    assert achats.a_recevoir_par_article().get(a.id, 0) == 0  # un brouillon ne compte pas
    achats.ajouter_ligne(cf, a, 5)  # même article : quantité cumulée
    assert cf.lignes.get().quantite == 25
    achats.envoyer(cf)
    cf.refresh_from_db()
    assert cf.statut == "envoyee" and cf.date_prevue == AUJ + datetime.timedelta(days=f.delai_jours)
    assert achats.a_recevoir_par_article()[a.id] == 25
    with pytest.raises(ErreurMetier):
        achats.ajouter_ligne(cf, a, 1)


def test_reception_partielle_puis_complete_avec_reallocation(base, magasin):
    fixer("15800", 0)
    attente = commande_confirmee("15800", 4)
    cf = cf_envoyee([("15800", 10)])
    lcf = cf.lignes.get()
    LigneCF = type(lcf)
    LigneCF.objects.filter(pk=lcf.pk).update(prix_achat_ht=Decimal("60.5000"))
    rec, servis = achats.recevoir(cf, {lcf.id: 6}, magasin, AUJ, bl_fournisseur="BLF-1")
    cf.refresh_from_db()
    s = StockArticle.objects.get(article__ref="15800")
    assert cf.statut == "partiellement_recue" and (s.physique, s.reserve) == (6, 4)
    assert [(l.commande_id, q) for l, q in servis] == [(attente.pk, 4)]
    m = MouvementStock.objects.get(type="reception", document=rec.numero)
    assert (m.quantite, m.stock_apres, m.utilisateur) == (6, 6, magasin) and cf.numero in m.motif
    assert MouvementStock.objects.filter(type="reservation", document=attente.numero).exists()
    assert Article.objects.get(ref="15800").prix_achat_ht == Decimal("60.50")  # dernier prix d'achat
    assert JournalAudit.objects.filter(objet_type="Article", changements__has_key="prix d'achat HT").exists()
    with pytest.raises(ErreurMetier, match="au plus 4"):
        achats.recevoir(cf, {lcf.id: 5}, magasin)  # sur-réception refusée
    achats.recevoir(cf, {lcf.id: 4}, magasin)
    cf.refresh_from_db()
    assert cf.statut == "recue" and achats.a_recevoir_par_article().get(lcf.article_id, 0) == 0


def test_reception_controles(base, magasin):
    f = Fournisseur.objects.get(code="FOU001")
    brouillon = achats.creer_cf(f, None, [(Article.objects.get(ref="18003"), 5, None)])
    with pytest.raises(ErreurMetier, match="envoyée"):
        achats.recevoir(brouillon, {brouillon.lignes.get().id: 5}, magasin)
    cf = cf_envoyee([("18003", 5)])
    with pytest.raises(ErreurMetier, match="futur"):
        achats.recevoir(cf, {cf.lignes.get().id: 5}, magasin, AUJ + datetime.timedelta(days=1))
    with pytest.raises(ErreurMetier, match="au moins une"):
        achats.recevoir(cf, {cf.lignes.get().id: 0}, magasin)


def test_solder_et_annuler(base, magasin):
    cf = cf_envoyee([("18003", 10)])
    achats.recevoir(cf, {cf.lignes.get().id: 4}, magasin)
    with pytest.raises(ErreurMetier):
        achats.annuler(cf)  # déjà partiellement reçue
    achats.solder(cf, "Article en rupture chez le fournisseur", magasin)
    cf.refresh_from_db()
    assert cf.statut == "soldee" and cf.lignes.get().reste == 0
    autre = cf_envoyee([("18003", 3)])
    achats.annuler(autre, "Erreur de saisie")
    autre.refresh_from_db()
    assert autre.statut == "annulee" and achats.a_recevoir_par_article().get(autre.lignes.get().article_id, 0) == 0


def test_en_retard(base):
    cf = cf_envoyee([("18003", 1)], jours=30)
    assert cf.en_retard


def test_propositions(base):
    fixer("R17102", 3)  # vendu par 10, seuil 20
    fixer("15625", 1)
    commande_confirmee("15625", 4)  # manque 3
    props = {p["article"].ref: p for lignes in achats.propositions().values() for p in lignes}
    r = props["R17102"]
    assert r["previsionnel"] == 3 and r["quantite"] == 40  # 2 × 20 − 3 = 37, arrondi au lot de 10
    m = props["15625"]
    assert m["manque"] == 3 and m["previsionnel"] == -3 and m["quantite"] == 9  # 2 × 3 + 3
    # une commande envoyée couvre le besoin : plus de proposition
    cf_envoyee([("15625", 9)])
    props = {p["article"].ref for lignes in achats.propositions().values() for p in lignes}
    assert "15625" not in props


def test_creer_depuis_propositions(base):
    f = Fournisseur.objects.get(code="FOU002")
    a = Article.objects.get(ref="R17102")
    cf = achats.creer_depuis_propositions(f, {a.id: 40})
    assert cf.statut == "brouillon" and cf.lignes.get().quantite == 40
    with pytest.raises(ErreurMetier):
        achats.creer_depuis_propositions(f, {a.id: 0})
