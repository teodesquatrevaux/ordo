from decimal import Decimal

import pytest

from catalogue.models import Article
from core.models import JournalAudit
from stock.models import StockArticle
from tiers.models import Client
from ventes import services as ventes
from ventes.models import Commande, LigneCommande


def nouvelle_commande(client, lignes):
    cmd = Commande.objects.create(client=client)
    for i, (ref, q) in enumerate(lignes, 1):
        l = LigneCommande(commande=cmd, numero=i, quantite=q)
        ventes.appliquer_article(l, Article.objects.get(ref=ref), client)
        ventes.controler_ligne(l)
        l.save()
    return cmd


def test_numerotation_continue(base):
    c = Client.objects.first()
    a, b = Commande.objects.create(client=c), Commande.objects.create(client=c)
    na, nb = int(a.numero.rsplit("-", 1)[1]), int(b.numero.rsplit("-", 1)[1])
    assert nb == na + 1 and a.numero.startswith("CC-")


def test_tarif_client_remise_famille_prioritaire(base):
    garnier = Client.objects.get(raison_sociale="Établissements Garnier Outillage")
    assert ventes.tarif_client(garnier, Article.objects.get(ref="R17101")) == Decimal("2.48")
    assert ventes.tarif_client(garnier, Article.objects.get(ref="18003")) == Decimal("18.53")
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    assert ventes.tarif_client(martin, Article.objects.get(ref="18003")) == Decimal("21.80")


def test_totaux_tva(base):
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    cmd = nouvelle_commande(martin, [("18003", 3), ("C17705", 7)])
    t = cmd.totaux()
    assert t["ht"] == Decimal("113.70")  # 3 × 21,80 + 7 × 6,90
    assert t["tva"] == Decimal("22.74") and t["ttc"] == Decimal("136.44")


def test_confirmation_reservation_partielle_et_annulation(base):
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    StockArticle.objects.filter(article__ref="15800").update(physique=3, reserve=0)
    cmd = nouvelle_commande(martin, [("15800", 5), ("18003", 2)])
    l15800 = cmd.lignes.get(article__ref="15800")
    assert l15800.stock_insuffisant  # alerte, non bloquante
    manques = ventes.confirmer(cmd)
    assert manques == ["15800 (3/5)"]
    assert StockArticle.objects.get(article__ref="15800").reserve == 3
    assert cmd.lignes.get(article__ref="15800").qte_reservee == 3
    ventes.annuler(Commande.objects.get(pk=cmd.pk))
    assert StockArticle.objects.get(article__ref="15800").reserve == 0
    assert Commande.objects.get(pk=cmd.pk).statut == "annulee"


def test_repasser_en_brouillon_libere(base):
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    cmd = nouvelle_commande(martin, [("18003", 2)])
    ventes.confirmer(cmd)
    ventes.repasser_en_brouillon(Commande.objects.get(pk=cmd.pk))
    assert StockArticle.objects.get(article__ref="18003").reserve == 0


def test_audit_prix_article(base, adv):
    from core.audit import contexte_audit
    a = Article.objects.get(ref="18003")
    with contexte_audit(utilisateur=adv, origine="écran"):
        a.prix_vente_ht = Decimal("22.50")
        a.save()
    e = JournalAudit.objects.filter(objet_type="Article", objet_id=str(a.pk), action="modification").latest("id")
    assert e.changements == {"prix de vente HT": ["21.80", "22.50"]}
    assert e.utilisateur == adv


def test_audit_statut_commande(base, adv):
    from core.audit import contexte_audit
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    with contexte_audit(utilisateur=adv):
        cmd = nouvelle_commande(martin, [("18003", 2)])
        ventes.confirmer(cmd)
    e = JournalAudit.objects.filter(objet_type="Commande", objet_id=str(cmd.pk), changements__has_key="statut").latest("id")
    assert e.changements["statut"] == ["Brouillon", "Confirmée"]
    assert JournalAudit.objects.filter(objet_type="StockArticle", parent_type="Article", action="modification").exists()
