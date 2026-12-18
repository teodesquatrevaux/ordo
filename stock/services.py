"""Règles du stock : mouvements, réservations et réallocation.

Dépôt unique. Disponible = physique − réservé. La réservation se fait à la confirmation de commande ; une entrée
de stock est réallouée automatiquement aux commandes en attente (date de livraison souhaitée la plus proche
d'abord, puis ordre de confirmation)."""
from django.db import transaction
from django.db.models import F

from stock.models import MouvementStock, StockArticle

STATUTS_OUVERTS = ("confirmee", "en_preparation", "partiellement_expediee")


class ErreurStock(Exception):
    pass


def _stock(article):
    stock, _ = StockArticle.objects.select_for_update().get_or_create(article=article)
    return stock


@transaction.atomic
def mouvement(article, type_, quantite, utilisateur=None, document="", motif="", variation_reserve=0):
    """Enregistre un mouvement (quantité signée) et met à jour le stock. Le physique ne peut pas devenir négatif."""
    stock = _stock(article)
    nouveau = stock.physique + quantite
    if nouveau < 0:
        raise ErreurStock(f"{article.ref} : stock physique insuffisant ({stock.physique}) pour sortir {-quantite}.")
    stock.physique = nouveau
    stock.reserve = max(stock.reserve + variation_reserve, 0)
    stock.save()
    return MouvementStock.objects.create(article=article, type=type_, quantite=quantite, stock_apres=nouveau,
                                         document=document[:50], motif=motif[:200], utilisateur=utilisateur)


def lignes_en_attente(article):
    """Lignes de commandes ouvertes de l'article, par priorité de service."""
    from ventes.models import LigneCommande

    lignes = (LigneCommande.objects.select_for_update(of=("self",))
              .filter(article=article, commande__statut__in=STATUTS_OUVERTS)
              .select_related("commande")
              .order_by(F("commande__date_livraison").asc(nulls_last=True), F("commande__confirmee_le").asc(nulls_last=True), "commande_id", "numero"))
    return [l for l in lignes if l.reliquat > 0]


def _tracer_reservation(stock, ligne, quantite, origine, utilisateur=None):
    """Trace une réservation ajoutée (> 0) ou reprise (< 0) : journal des mouvements et journal d'audit."""
    from core.audit import enregistrer

    cmd = ligne.commande
    if quantite > 0:
        texte = f"Réallocation ({origine}) : {quantite} × {stock.article.ref} réservé(s) pour {cmd.numero}"
    else:
        texte = f"Réservation reprise ({origine}) : {-quantite} × {stock.article.ref} retiré(s) à {cmd.numero}"
    MouvementStock.objects.create(article=stock.article, type="reservation" if quantite > 0 else "liberation", quantite=0,
                                  variation_reserve=quantite, stock_apres=stock.physique, document=cmd.numero,
                                  motif=texte[:200], utilisateur=utilisateur)
    enregistrer(ligne, "action", message=texte, parent=cmd)


@transaction.atomic
def reallouer(article, origine="stock libéré", utilisateur=None):
    """Réserve le stock disponible pour les quantités en attente (manques) des lignes ouvertes, par priorité.
    Ne retire jamais une réservation existante. Renvoie la liste des (ligne, quantité ajoutée)."""
    stock = _stock(article)
    libre = stock.disponible
    servis = []
    if libre <= 0:
        return servis
    for ligne in lignes_en_attente(article):
        besoin = ligne.manque
        if besoin <= 0:
            continue
        q = min(besoin, libre)
        ligne.qte_reservee += q
        ligne.save(update_fields=["qte_reservee"])
        stock.reserve += q
        libre -= q
        servis.append((ligne, q))
        if libre <= 0:
            break
    stock.save()
    for ligne, q in servis:
        _tracer_reservation(stock, ligne, q, origine, utilisateur)
    return servis


@transaction.atomic
def desallouer_excedent(article, origine="correction de stock", utilisateur=None):
    """Si le réservé dépasse le physique (correction à la baisse), reprend les réservations les moins prioritaires."""
    stock = _stock(article)
    excedent = stock.reserve - stock.physique
    repris = []
    if excedent <= 0:
        return repris
    for ligne in reversed(lignes_en_attente(article)):
        if ligne.qte_reservee <= 0:
            continue
        q = min(ligne.qte_reservee, excedent)
        ligne.qte_reservee -= q
        ligne.save(update_fields=["qte_reservee"])
        stock.reserve -= q
        excedent -= q
        repris.append((ligne, q))
        if excedent <= 0:
            break
    stock.reserve = max(stock.reserve, 0)
    stock.save()
    for ligne, q in repris:
        _tracer_reservation(stock, ligne, -q, origine, utilisateur)
    return repris


@transaction.atomic
def entree(article, quantite, utilisateur=None, motif="", type_="entree", document=""):
    if quantite <= 0:
        raise ErreurStock("La quantité d'une entrée doit être positive.")
    m = mouvement(article, type_, quantite, utilisateur, document, motif)
    return m, reallouer(article, f"entrée de stock : {motif or type_}", utilisateur)


@transaction.atomic
def sortie(article, quantite, utilisateur=None, motif=""):
    """Sortie manuelle (casse, échantillon, usage interne…). Ne peut pas prendre du stock réservé."""
    if quantite <= 0:
        raise ErreurStock("La quantité d'une sortie doit être positive.")
    stock = _stock(article)
    if quantite > stock.disponible:
        raise ErreurStock(f"{article.ref} : seulement {max(stock.disponible, 0)} disponible(s) ; le stock réservé pour des commandes "
                          "ne peut pas être sorti manuellement (faites une correction de stock si le physique est faux).")
    return mouvement(article, "sortie", -quantite, utilisateur, motif=motif)


@transaction.atomic
def correction(article, nouvelle_quantite, utilisateur=None, motif=""):
    """Correction manuelle après comptage : le physique devient la quantité comptée."""
    if nouvelle_quantite < 0:
        raise ErreurStock("La quantité comptée ne peut pas être négative.")
    if not motif.strip():
        raise ErreurStock("Indiquez le motif de la correction.")
    stock = _stock(article)
    ecart = nouvelle_quantite - stock.physique
    if ecart == 0:
        raise ErreurStock("La quantité comptée est égale au stock actuel : aucune correction.")
    m = mouvement(article, "correction", ecart, utilisateur, motif=motif)
    if ecart > 0:
        return m, reallouer(article, f"correction de stock : {motif}", utilisateur), []
    return m, [], desallouer_excedent(article, f"correction de stock : {motif}", utilisateur)


def cle_priorite(commande):
    """Ordre de service des commandes : date de livraison souhaitée (vide en dernier), confirmation, numéro."""
    import datetime
    return (commande.date_livraison or datetime.date.max,
            commande.confirmee_le or datetime.datetime.max.replace(tzinfo=datetime.timezone.utc), commande.id)


def attentes_prioritaires(article, commande):
    """Lignes d'autres commandes plus prioritaires que « commande » qui attendent ce stock (manque > 0)."""
    from ventes.models import LigneCommande
    lignes = (LigneCommande.objects.filter(article=article, commande__statut__in=STATUTS_OUVERTS)
              .exclude(commande=commande).select_related("commande"))
    ref = cle_priorite(commande)
    return [l for l in lignes if l.manque > 0 and cle_priorite(l.commande) < ref]
