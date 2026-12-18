"""Mouvements de stock, réservations et réallocation."""
import pytest

from catalogue.models import Article
from stock import services
from stock.models import MouvementStock, StockArticle
from tiers.models import Client
from ventes import services as ventes
from ventes.models import Commande, LigneCommande


def stock(ref):
    return StockArticle.objects.get(article__ref=ref)


def fixer(ref, physique, reserve=0):
    StockArticle.objects.filter(article__ref=ref).update(physique=physique, reserve=reserve)


def commande_confirmee(ref, q, date_livraison=None, client="Atelier Martin Précision"):
    c = Client.objects.get(raison_sociale=client)
    cmd = Commande.objects.create(client=c, date_livraison=date_livraison)
    l = LigneCommande(commande=cmd, numero=1, quantite=q)
    ventes.appliquer_article(l, Article.objects.get(ref=ref), c)
    ventes.controler_ligne(l)
    l.save()
    ventes.confirmer(cmd)
    return Commande.objects.get(pk=cmd.pk)


def test_entree_cree_un_mouvement(base, magasin):
    fixer("15600", 10)
    m, servis = services.entree(Article.objects.get(ref="15600"), 5, magasin, "Réassort")
    assert stock("15600").physique == 15
    assert (m.type, m.quantite, m.stock_apres, m.utilisateur) == ("entree", 5, 15, magasin)
    assert servis == []


def test_entree_reallouee_aux_commandes_en_attente_par_priorite(base, magasin):
    import datetime
    fixer("15800", 0)
    tard = commande_confirmee("15800", 2, datetime.date(2027, 1, 30))
    tot = commande_confirmee("15800", 3, datetime.date(2027, 1, 10))
    assert tot.lignes.get().qte_reservee == 0
    _, servis = services.entree(Article.objects.get(ref="15800"), 4, magasin)
    # la commande à livrer le plus tôt est servie en premier
    assert tot.lignes.get().qte_reservee == 3 and tard.lignes.get().qte_reservee == 1
    assert stock("15800").reserve == 4 and stock("15800").disponible == 0
    assert [(l.commande_id, q) for l, q in servis] == [(tot.pk, 3), (tard.pk, 1)]


def test_sortie_limitee_au_disponible(base, magasin):
    fixer("15625", 10)
    commande_confirmee("15625", 8)
    with pytest.raises(services.ErreurStock, match="disponible"):
        services.sortie(Article.objects.get(ref="15625"), 3, magasin, "Casse")
    services.sortie(Article.objects.get(ref="15625"), 2, magasin, "Casse")
    s = stock("15625")
    assert (s.physique, s.reserve) == (8, 8)
    assert MouvementStock.objects.filter(article__ref="15625", type="sortie", quantite=-2).exists()


def test_quantites_invalides(base, magasin):
    a = Article.objects.get(ref="15625")
    for f, q in [(services.entree, 0), (services.sortie, -1)]:
        with pytest.raises(services.ErreurStock):
            f(a, q, magasin)
    with pytest.raises(services.ErreurStock, match="motif"):
        services.correction(a, 3, magasin, "")
    with pytest.raises(services.ErreurStock):
        services.correction(a, -1, magasin, "x")


def test_correction_a_la_baisse_reprend_les_reservations_les_moins_prioritaires(base, magasin):
    import datetime
    fixer("16980", 10)
    prioritaire = commande_confirmee("16980", 4, datetime.date(2027, 1, 5))
    secondaire = commande_confirmee("16980", 5, datetime.date(2027, 2, 5))
    _, servis, repris = services.correction(Article.objects.get(ref="16980"), 6, magasin, "Comptage")
    assert prioritaire.lignes.get().qte_reservee == 4
    assert secondaire.lignes.get().qte_reservee == 2
    s = stock("16980")
    assert (s.physique, s.reserve) == (6, 6)
    m = MouvementStock.objects.filter(article__ref="16980", type="correction").latest("id")
    assert (m.quantite, m.stock_apres, m.motif) == (-4, 6, "Comptage")


def test_correction_a_la_hausse_realloue(base, magasin):
    fixer("16990", 1)
    cmd = commande_confirmee("16990", 3)
    assert cmd.lignes.get().qte_reservee == 1
    services.correction(Article.objects.get(ref="16990"), 5, magasin, "Comptage")
    assert cmd.lignes.get().qte_reservee == 3 and stock("16990").reserve == 3


def test_annulation_rend_le_stock_aux_autres_commandes(base):
    fixer("16901", 2)
    premiere = commande_confirmee("16901", 2)
    seconde = commande_confirmee("16901", 2)
    assert seconde.lignes.get().qte_reservee == 0
    ventes.annuler(premiere, "Client a annulé")
    assert seconde.lignes.get().qte_reservee == 2 and stock("16901").reserve == 2


def test_stock_physique_jamais_negatif(base, magasin):
    fixer("M10A", 1)
    with pytest.raises(services.ErreurStock):
        services.mouvement(Article.objects.get(ref="M10A"), "expedition", -2, magasin)
    assert stock("M10A").physique == 1


def test_reallocation_ne_reprend_jamais_une_reservation_et_est_tracee(base, magasin):
    import datetime
    from core.models import JournalAudit
    fixer("15800", 3)
    servie = commande_confirmee("15800", 3, datetime.date(2027, 3, 1))  # peu prioritaire mais déjà réservée
    prioritaire = commande_confirmee("15800", 4, datetime.date(2027, 1, 1))  # plus prioritaire, rien de réservé
    assert (servie.lignes.get().qte_reservee, prioritaire.lignes.get().qte_reservee) == (3, 0)
    services.entree(Article.objects.get(ref="15800"), 2, magasin, "Réassort")
    # la réservation existante est conservée ; seule la quantité en attente est servie
    assert (servie.lignes.get().qte_reservee, prioritaire.lignes.get().qte_reservee) == (3, 2)
    m = MouvementStock.objects.get(article__ref="15800", type="reservation")
    assert (m.quantite, m.variation_reserve, m.document, m.utilisateur) == (0, 2, prioritaire.numero, magasin)
    assert "Réassort" in m.motif
    e = JournalAudit.objects.get(action="action", parent_type="Commande", parent_id=str(prioritaire.pk), message__startswith="Réallocation")
    assert prioritaire.numero in e.message and "15800" in e.message


def test_reprise_de_reservation_tracee(base, magasin):
    fixer("16980", 4)
    cmd = commande_confirmee("16980", 4)
    services.correction(Article.objects.get(ref="16980"), 1, magasin, "Comptage")
    m = MouvementStock.objects.get(article__ref="16980", type="liberation")
    assert (m.variation_reserve, m.document) == (-3, cmd.numero)
