"""Préparation et expédition : bons de livraison, livraisons partielles, reliquats."""
from django.db import transaction
from django.utils import timezone

from core.audit import enregistrer
from expeditions.models import BonLivraison, LigneBL
from stock import services as stock
from stock.models import StockArticle
from ventes.models import Commande
from ventes.services import ErreurMetier

STATUTS_EXPEDIABLES = ("confirmee", "partiellement_expediee")


class AvertissementPriorite(ErreurMetier):
    """Le BL utiliserait du stock libre attendu par des commandes plus prioritaires."""

    def __init__(self, conflits):
        self.conflits = conflits
        details = "; ".join(f"{c['ref']} : {c['hors_reserve']} pris sur le stock libre, attendu par "
                            + ", ".join(f"{l.commande.numero} (manque {l.manque})" for l in c["lignes"]) for c in conflits)
        super().__init__(f"Ce BL utilise du stock libre attendu par des commandes plus prioritaires — {details}.")


def conflits_priorite(bl):
    """Lignes du BL qui expédient au-delà de leur réservation en prenant du stock libre dont des commandes plus
    prioritaires ont besoin. Liste de {ref, hors_reserve, lignes}."""
    conflits = []
    for lbl in bl.lignes.select_related("ligne_commande", "ligne_commande__article", "ligne_commande__article__stock"):
        lc = lbl.ligne_commande
        hors_reserve = lbl.quantite - min(lbl.quantite, lc.qte_reservee)
        if hors_reserve <= 0:
            continue
        attentes = stock.attentes_prioritaires(lc.article, bl.commande)
        dispo = lc.article.stock.disponible if hasattr(lc.article, "stock") else 0
        libre_pour_nous = dispo - sum(l.manque for l in attentes)
        if attentes and hors_reserve > max(libre_pour_nous, 0):
            conflits.append({"ref": lc.article.ref, "hors_reserve": hors_reserve, "lignes": attentes})
    return conflits


def maj_statut(commande):
    """Statut logistique de la commande d'après ses BL et ses reliquats."""
    commande = Commande.objects.get(pk=commande.pk)
    if commande.statut not in ("confirmee", "en_preparation", "partiellement_expediee", "expediee"):
        return commande
    lignes = list(commande.lignes.all())
    livre = any(l.qte_livree > 0 for l in lignes)
    if commande.bons_livraison.filter(statut="preparation").exists():
        nouveau = "en_preparation"
    elif lignes and all(l.reliquat == 0 for l in lignes):
        nouveau = "expediee" if livre else "confirmee"
    elif livre:
        nouveau = "partiellement_expediee"
    else:
        nouveau = "confirmee"
    if nouveau != commande.statut:
        commande.statut = nouveau
        commande.save(update_fields=["statut", "modifie_le"])
    if nouveau == "expediee":
        # une commande déjà facturée en partie passe directement au statut de facturation
        from facturation.services import maj_statut_commande
        commande = maj_statut_commande(commande)
    return commande


def adresse_texte(commande):
    lignes = [commande.client.raison_sociale] if commande.client else []
    if commande.adresse_livraison:
        lignes += commande.adresse_livraison.lignes()
    return "\n".join(lignes)


def proposition(ligne):
    """Quantité proposée à l'expédition : le reste à livrer couvert par la réservation."""
    return min(ligne.reliquat, ligne.qte_reservee)


@transaction.atomic
def creer_bl(commande, utilisateur=None):
    commande = Commande.objects.select_for_update().get(pk=commande.pk)
    if commande.bons_livraison.filter(statut="preparation").exists():
        raise ErreurMetier("Un BL est déjà en préparation pour cette commande.")
    if commande.statut not in STATUTS_EXPEDIABLES:
        raise ErreurMetier(f"La commande {commande.numero} n'est pas à expédier (statut : {commande.get_statut_display()}).")
    lignes = [l for l in commande.lignes.select_related("article").order_by("numero") if l.reliquat > 0]
    if not any(proposition(l) for l in lignes):
        raise ErreurMetier("Aucune quantité réservée à expédier : le stock manque pour toutes les lignes (voir Reliquats).")
    bl = BonLivraison.objects.create(commande=commande, adresse_livraison=adresse_texte(commande), cree_par=utilisateur)
    for l in lignes:
        LigneBL.objects.create(bl=bl, ligne_commande=l, quantite=proposition(l))
    maj_statut(commande)
    return bl


@transaction.atomic
def modifier_quantites(bl, quantites):
    """quantites : {id LigneBL: quantité}. Contrôle : 0 ≤ quantité ≤ reste à livrer."""
    if bl.statut != "preparation":
        raise ErreurMetier("Ce BL n'est plus modifiable.")
    erreurs = []
    for lbl in bl.lignes.select_related("ligne_commande", "ligne_commande__article"):
        if lbl.id not in quantites:
            continue
        q = quantites[lbl.id]
        lc = lbl.ligne_commande
        if q < 0 or q > lc.reliquat:
            erreurs.append(f"{lc.article.ref} : entre 0 et {lc.reliquat} (reste à livrer).")
            continue
        if q != lbl.quantite:
            lbl.quantite = q
            lbl.save()
    if erreurs:
        raise ErreurMetier(" ".join(erreurs))


@transaction.atomic
def expedier(bl, utilisateur=None, date_expedition=None, forcer=False):
    """Valide l'expédition : sortie de stock, consommation des réservations, quantités livrées, statut commande.
    Si du stock libre attendu par une commande plus prioritaire serait utilisé, lève AvertissementPriorite
    (sauf forcer=True, tracé dans le journal d'audit)."""
    bl = BonLivraison.objects.select_for_update().get(pk=bl.pk)
    if bl.statut != "preparation":
        raise ErreurMetier("Ce BL a déjà été validé ou annulé.")
    conflits = conflits_priorite(bl)
    if conflits and not forcer:
        raise AvertissementPriorite(conflits)
    if conflits:
        enregistrer(bl, "action", message=f"Expédition validée malgré l'avertissement de priorité : {AvertissementPriorite(conflits)}")
    lignes = [l for l in bl.lignes.select_related("ligne_commande", "ligne_commande__article") if l.quantite > 0]
    if not lignes:
        raise ErreurMetier("Le BL ne contient aucune quantité à expédier.")
    for lbl in lignes:
        lc = type(lbl.ligne_commande).objects.select_for_update().get(pk=lbl.ligne_commande_id)
        if lbl.quantite > lc.reliquat:
            raise ErreurMetier(f"{lc.article.ref} : {lbl.quantite} dépasse le reste à livrer ({lc.reliquat}).")
        s = StockArticle.objects.select_for_update().get_or_create(article=lc.article)[0]
        sur_reserve = min(lbl.quantite, lc.qte_reservee)
        hors_reserve = lbl.quantite - sur_reserve
        if hors_reserve > max(s.disponible, 0):
            raise ErreurMetier(f"{lc.article.ref} : stock insuffisant ({lc.qte_reservee} réservé(s) pour cette commande, "
                               f"{max(s.disponible, 0)} disponible(s), {lbl.quantite} à expédier).")
        stock.mouvement(lc.article, "expedition", -lbl.quantite, utilisateur, document=bl.numero,
                        motif=f"Commande {bl.commande.numero}", variation_reserve=-sur_reserve)
        lc.qte_livree += lbl.quantite
        lc.qte_reservee -= sur_reserve
        lc.save(update_fields=["qte_livree", "qte_reservee"])
    # les lignes à 0 restent sur le BL : le client y voit ce qui reste à livrer
    bl.statut = "expedie"
    bl.date_expedition = date_expedition or timezone.localdate()
    bl.expedie_par = utilisateur
    bl.expedie_le = timezone.now()
    bl.save()
    maj_statut(bl.commande)
    return bl


@transaction.atomic
def annuler_bl(bl):
    if bl.statut != "preparation":
        raise ErreurMetier("Seul un BL en préparation peut être annulé (un BL expédié a déjà sorti le stock).")
    bl.statut = "annule"
    bl.save()
    maj_statut(bl.commande)


@transaction.atomic
def solder_reliquats(commande, motif, utilisateur=None):
    """Le client renonce au reste à livrer : les reliquats sont soldés et leurs réservations libérées."""
    commande = Commande.objects.select_for_update().get(pk=commande.pk)
    if commande.statut not in STATUTS_EXPEDIABLES:
        raise ErreurMetier("Seule une commande confirmée ou partiellement expédiée, sans BL en préparation, peut être soldée.")
    if not motif.strip():
        raise ErreurMetier("Indiquez le motif (ex. « le client renonce au reliquat »).")
    lignes = [l for l in commande.lignes.select_related("article") if l.reliquat > 0]
    if not lignes:
        raise ErreurMetier("Aucun reliquat à solder.")
    if not any(l.qte_livree for l in commande.lignes.all()):
        raise ErreurMetier("Rien n'a encore été livré : annulez plutôt la commande.")
    articles = []
    for l in lignes:
        if l.qte_reservee:
            s = StockArticle.objects.select_for_update().get(article=l.article)
            s.reserve = max(s.reserve - l.qte_reservee, 0)
            s.save()
            articles.append(l.article)
        l.qte_soldee += l.reliquat
        l.qte_reservee = 0
        l.save(update_fields=["qte_soldee", "qte_reservee"])
    commande = maj_statut(commande)
    enregistrer(commande, "action", message=f"Reliquats soldés : {motif}")
    for a in articles:
        stock.reallouer(a, f"reliquat soldé de {commande.numero}", utilisateur)
    return commande
