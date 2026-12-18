"""Règles métier des commandes : tarif client, contrôles de ligne, confirmation et réservation de stock."""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from core.audit import enregistrer
from stock.models import StockArticle

DEUX = Decimal("0.01")


class ErreurMetier(Exception):
    pass


def tarif_client(client, article):
    """Prix de vente HT de l'article moins la remise la plus spécifique du client (famille, sinon globale)."""
    if article is None or article.prix_vente_ht is None:
        return None
    if client is None:
        return article.prix_vente_ht
    remise = client.remise_pour(article.famille_id)
    return (article.prix_vente_ht * (Decimal("100") - remise) / Decimal("100")).quantize(DEUX, ROUND_HALF_UP)


def controler_ligne(ligne, motifs_import=()):
    """Recalcule les motifs d'une ligne à partir de son état actuel.

    motifs_import : motifs constatés à la lecture du fichier (prix vide, quantité illisible…) qui restent
    tant que l'ADV n'a pas revu la ligne."""
    motifs = []
    article = ligne.article
    if article is None:
        motifs.append("ref_inconnue")
    elif not article.actif:
        motifs.append("article_inactif")

    if "qte_invalide" in motifs_import and ligne.quantite is None:
        motifs.append("qte_invalide")
    elif ligne.quantite is None or ligne.quantite <= 0:
        motifs.append("qte_vide")
    elif article is not None and (article.pack_size or 1) > 1 and ligne.quantite % article.pack_size and not ligne.conditionnement_accepte:
        motifs.append("conditionnement")

    if "prix_invalide" in motifs_import and ligne.prix_unitaire_ht is None:
        motifs.append("prix_invalide")
    elif ligne.prix_unitaire_ht is None:
        motifs.append("prix_absent")
    elif "prix_vide" in motifs_import:
        motifs.append("prix_vide")

    if ligne.ecart_prix:
        motifs.append("ecart_prix")
    ligne.motifs = motifs
    return motifs


def appliquer_article(ligne, article, client):
    """Rattache un article à la ligne : désignation, TVA, tarif client (et prix si absent)."""
    change = ligne.article_id != (article.id if article else None)
    ligne.article = article
    if article is not None:
        # la désignation du catalogue fait foi sur les documents ; celle reçue reste dans donnees_import
        if change or not ligne.designation:
            ligne.designation = article.designation
        ligne.taux_tva = article.taux_tva
        ligne.prix_tarif_ht = tarif_client(client, article)
        if ligne.prix_unitaire_ht is None and ligne.prix_tarif_ht is not None:
            ligne.prix_unitaire_ht = ligne.prix_tarif_ht
            ligne.origine_prix = "tarif"
    else:
        ligne.prix_tarif_ht = None


def recalculer_tarifs(commande):
    """Après un changement de client : met à jour le tarif client de chaque ligne et les contrôles."""
    for ligne in commande.lignes.select_related("article"):
        ligne.prix_tarif_ht = tarif_client(commande.client, ligne.article)
        if ligne.origine_prix == "tarif" and ligne.prix_tarif_ht is not None:
            ligne.prix_unitaire_ht = ligne.prix_tarif_ht
        motifs_import = [m for m in ligne.motifs if m in ("prix_vide", "qte_invalide", "prix_invalide")]
        controler_ligne(ligne, motifs_import)
        ligne.save()


def definir_client(commande, client):
    commande.client = client
    commande.adresse_livraison = client.adresse_livraison if client else None
    commande.adresse_facturation = client.adresse_facturation if client else None
    commande.save()
    recalculer_tarifs(commande)


def raisons_blocage(commande):
    raisons = []
    if commande.statut != "brouillon":
        raisons.append("La commande n'est pas en brouillon.")
    if commande.client_id is None:
        raisons.append("Client inconnu : choisissez ou créez le client.")
    lignes = list(commande.lignes.all())
    if not lignes:
        raisons.append("La commande n'a aucune ligne.")
    n = sum(1 for l in lignes if l.a_verifier)
    if n:
        raisons.append(f"{n} ligne(s) à vérifier.")
    return raisons


@transaction.atomic
def confirmer(commande):
    """Brouillon -> confirmée. Réserve le stock disponible ligne par ligne (réservation partielle possible)."""
    commande = type(commande).objects.select_for_update().get(pk=commande.pk)
    raisons = raisons_blocage(commande)
    if raisons:
        raise ErreurMetier(" ".join(raisons))
    manques = []
    for ligne in commande.lignes.select_related("article"):
        stock, _ = StockArticle.objects.select_for_update().get_or_create(article=ligne.article)
        a_reserver = max(min(ligne.reliquat, stock.disponible), 0)
        if a_reserver < ligne.quantite:
            manques.append(f"{ligne.article.ref} ({a_reserver}/{ligne.quantite})")
        if a_reserver:
            stock.reserve += a_reserver
            stock.save()
        ligne.qte_reservee = a_reserver
        ligne.save()
    commande.statut = "confirmee"
    commande.confirmee_le = timezone.now()
    commande.save()
    return manques


@transaction.atomic
def liberer_reservations(commande):
    """Rend au stock les réservations de la commande, puis les réalloue aux autres commandes en attente.
    À appeler après avoir sorti la commande des statuts ouverts."""
    from stock.services import reallouer

    liberes = []
    for ligne in commande.lignes.select_related("article"):
        if ligne.qte_reservee and ligne.article_id:
            stock = StockArticle.objects.select_for_update().get(article=ligne.article)
            stock.reserve = max(stock.reserve - ligne.qte_reservee, 0)
            stock.save()
            ligne.qte_reservee = 0
            ligne.save()
            liberes.append(ligne.article)
    for article in liberes:
        reallouer(article, f"réservations libérées par {commande.numero} ({commande.get_statut_display().lower()})")


@transaction.atomic
def repasser_en_brouillon(commande):
    if commande.statut != "confirmee" or commande.lignes.filter(qte_livree__gt=0).exists():
        raise ErreurMetier("Seule une commande confirmée, sans BL en préparation ni livraison, peut repasser en brouillon.")
    commande.statut = "brouillon"
    commande.confirmee_le = None
    commande.save()
    liberer_reservations(commande)


@transaction.atomic
def annuler(commande, motif=""):
    if commande.statut not in ("brouillon", "confirmee") or commande.lignes.filter(qte_livree__gt=0).exists():
        raise ErreurMetier("Une commande en préparation, expédiée (même partiellement) ou facturée ne peut plus être annulée : "
                           "soldez ses reliquats.")
    commande.statut = "annulee"
    commande.save()
    liberer_reservations(commande)
    if motif:
        enregistrer(commande, "action", message=f"Annulation : {motif}")


def renumeroter(commande):
    for i, ligne in enumerate(commande.lignes.order_by("numero", "id"), 1):
        if ligne.numero != i:
            ligne.numero = i
            ligne.save(update_fields=["numero"])
