"""Bons de livraison : livraisons partielles, reliquats, sorties de stock."""
import pytest

from catalogue.models import Article
from core.models import JournalAudit
from expeditions import services as exp
from expeditions.models import BonLivraison
from stock import services as stock
from stock.models import MouvementStock, StockArticle
from tests.test_stock import commande_confirmee, fixer
from ventes import services as ventes
from ventes.models import Commande
from ventes.services import ErreurMetier


def s(ref):
    return StockArticle.objects.get(article__ref=ref)


def test_livraison_complete(base, magasin):
    fixer("18003", 20)
    cmd = commande_confirmee("18003", 5)
    bl = exp.creer_bl(cmd, magasin)
    assert Commande.objects.get(pk=cmd.pk).statut == "en_preparation"
    assert bl.lignes.get().quantite == 5 and bl.numero.startswith("BL-")
    exp.expedier(bl, magasin)
    cmd.refresh_from_db()
    ligne = cmd.lignes.get()
    assert cmd.statut == "expediee" and (ligne.qte_livree, ligne.qte_reservee, ligne.reliquat) == (5, 0, 0)
    assert (s("18003").physique, s("18003").reserve) == (15, 0)
    m = MouvementStock.objects.get(document=bl.numero)
    assert (m.type, m.quantite, m.stock_apres) == ("expedition", -5, 15)


def test_livraison_partielle_puis_reliquat(base, magasin):
    fixer("15800", 3)
    cmd = commande_confirmee("15800", 5)
    bl1 = exp.creer_bl(cmd, magasin)
    assert bl1.lignes.get().quantite == 3  # proposition = réservé
    exp.expedier(bl1, magasin)
    cmd.refresh_from_db()
    ligne = cmd.lignes.get()
    assert cmd.statut == "partiellement_expediee" and ligne.reliquat == 2 and ligne.manque == 2
    with pytest.raises(ErreurMetier, match="Aucune quantité réservée"):
        exp.creer_bl(cmd, magasin)
    stock.entree(Article.objects.get(ref="15800"), 10, magasin, "Réassort")
    assert cmd.lignes.get().qte_reservee == 2  # le reliquat est réservé à l'arrivée du stock
    bl2 = exp.creer_bl(cmd, magasin)
    exp.expedier(bl2, magasin)
    cmd.refresh_from_db()
    assert cmd.statut == "expediee" and cmd.lignes.get().qte_livree == 5
    assert (s("15800").physique, s("15800").reserve) == (8, 0)
    # sur le 2e BL, « déjà livré » = 3 et reste après = 0
    bl1.refresh_from_db()
    bl2.refresh_from_db()
    l2 = bl2.lignes.get()
    assert (l2.livre_avant, l2.reliquat_apres) == (3, 0)
    assert (bl1.lignes.get().livre_avant, bl1.lignes.get().reliquat_apres) == (0, 2)


def test_quantite_ajustee_et_controles(base, magasin):
    fixer("469200", 10)
    cmd = commande_confirmee("469200", 4)
    bl = exp.creer_bl(cmd, magasin)
    lbl = bl.lignes.get()
    with pytest.raises(ErreurMetier, match="reste à livrer"):
        exp.modifier_quantites(bl, {lbl.id: 5})
    exp.modifier_quantites(bl, {lbl.id: 1})
    exp.expedier(bl, magasin)
    cmd.refresh_from_db()
    ligne = cmd.lignes.get()
    assert cmd.statut == "partiellement_expediee" and (ligne.qte_livree, ligne.qte_reservee) == (1, 3)
    assert (s("469200").physique, s("469200").reserve) == (9, 3)


def test_expedition_au_dela_du_reserve(base, magasin):
    fixer("469201", 2)
    cmd = commande_confirmee("469201", 4)  # 2 réservés, 2 en manque
    bl = exp.creer_bl(cmd, magasin)
    lbl = bl.lignes.get()
    assert lbl.quantite == 2
    exp.modifier_quantites(bl, {lbl.id: 4})
    with pytest.raises(ErreurMetier, match="stock insuffisant"):
        exp.expedier(bl, magasin)  # 2 réservés + 0 disponible < 4
    StockArticle.objects.filter(article__ref="469201").update(physique=6)  # stock libre arrivé hors réallocation
    exp.expedier(bl, magasin)  # 2 sur la réservation + 2 pris sur le disponible
    assert (s("469201").physique, s("469201").reserve) == (2, 0)
    assert Commande.objects.get(pk=cmd.pk).statut == "expediee"


def test_bl_vide_et_annulation(base, magasin):
    fixer("15625", 10)
    cmd = commande_confirmee("15625", 2)
    bl = exp.creer_bl(cmd, magasin)
    with pytest.raises(ErreurMetier, match="déjà en préparation"):
        exp.creer_bl(cmd, magasin)
    exp.modifier_quantites(bl, {bl.lignes.get().id: 0})
    with pytest.raises(ErreurMetier, match="aucune quantité"):
        exp.expedier(bl, magasin)
    exp.annuler_bl(bl)
    assert Commande.objects.get(pk=cmd.pk).statut == "confirmee"
    assert s("15625").reserve == 2  # la réservation reste acquise
    with pytest.raises(ErreurMetier):
        exp.annuler_bl(BonLivraison.objects.get(pk=bl.pk))


def test_solder_les_reliquats(base, magasin):
    fixer("15600", 2)
    cmd = commande_confirmee("15600", 5)
    exp.expedier(exp.creer_bl(cmd, magasin), magasin)
    with pytest.raises(ErreurMetier, match="motif"):
        exp.solder_reliquats(cmd, "", magasin)
    cmd = exp.solder_reliquats(cmd, "Le client renonce", magasin)
    ligne = cmd.lignes.get()
    assert cmd.statut == "expediee" and (ligne.qte_livree, ligne.qte_soldee, ligne.reliquat) == (2, 3, 0)
    assert JournalAudit.objects.filter(objet_type="Commande", objet_id=str(cmd.pk), message__contains="Reliquats soldés").exists()


def test_commande_livree_ne_peut_plus_etre_annulee(base, magasin):
    fixer("1744", 5)
    cmd = commande_confirmee("1744", 4)
    bl = exp.creer_bl(cmd, magasin)
    exp.modifier_quantites(bl, {bl.lignes.get().id: 1})
    exp.expedier(bl, magasin)
    cmd.refresh_from_db()
    with pytest.raises(ErreurMetier):
        ventes.annuler(cmd)
    with pytest.raises(ErreurMetier):
        ventes.repasser_en_brouillon(cmd)


def test_audit_bl(base, magasin):
    from core.audit import contexte_audit
    fixer("18003", 20)
    cmd = commande_confirmee("18003", 1)
    with contexte_audit(utilisateur=magasin):
        bl = exp.creer_bl(cmd, magasin)
        exp.expedier(bl, magasin)
    e = JournalAudit.objects.filter(objet_type="BonLivraison", objet_id=str(bl.pk), action="modification").latest("id")
    assert e.changements["statut"] == ["En préparation", "Expédié"] and e.parent_type == "Commande"


def test_avertissement_priorite_avant_validation(base, magasin):
    import datetime
    fixer("16116", 1)
    peu_prioritaire = commande_confirmee("16116", 3, datetime.date(2027, 3, 1))  # 1 réservé
    prioritaire = commande_confirmee("16116", 2, datetime.date(2027, 1, 1))  # rien de réservé
    StockArticle.objects.filter(article__ref="16116").update(physique=3)  # 2 libres, non encore réalloués
    bl = exp.creer_bl(peu_prioritaire, magasin)
    exp.modifier_quantites(bl, {bl.lignes.get().id: 3})  # 1 réservé + 2 pris sur le libre attendu par « prioritaire »
    assert exp.conflits_priorite(bl)[0]["lignes"][0].commande_id == prioritaire.pk
    with pytest.raises(exp.AvertissementPriorite, match=prioritaire.numero):
        exp.expedier(bl, magasin)
    assert BonLivraison.objects.get(pk=bl.pk).statut == "preparation"
    # sans dépasser la réservation : pas d'avertissement
    exp.modifier_quantites(bl, {bl.lignes.get().id: 1})
    assert exp.conflits_priorite(bl) == []
    exp.modifier_quantites(bl, {bl.lignes.get().id: 3})
    exp.expedier(bl, magasin, forcer=True)
    assert JournalAudit.objects.filter(objet_type="BonLivraison", objet_id=str(bl.pk), message__contains="malgré").exists()


def test_pas_d_avertissement_si_le_libre_suffit(base, magasin):
    import datetime
    fixer("16116", 1)
    peu_prioritaire = commande_confirmee("16116", 2, datetime.date(2027, 3, 1))
    commande_confirmee("16116", 1, datetime.date(2027, 1, 1))
    StockArticle.objects.filter(article__ref="16116").update(physique=5)  # 4 libres : 1 attendu ailleurs, 3 restent
    bl = exp.creer_bl(peu_prioritaire, magasin)
    exp.modifier_quantites(bl, {bl.lignes.get().id: 2})
    assert exp.conflits_priorite(bl) == []
