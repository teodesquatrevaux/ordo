"""Achats : commandes fournisseurs, réceptions (entrée en stock + réallocation), stock à recevoir, propositions."""
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Max, Sum
from django.utils import timezone

from achats.models import CommandeFournisseur, LigneCF, LigneReception, Reception
from catalogue.models import Article
from core.audit import enregistrer
from stock import services as stock
from stock.services import STATUTS_OUVERTS
from ventes.models import LigneCommande
from ventes.services import ErreurMetier


# --- stock à recevoir et propositions -----------------------------------------------------------------------------

def a_recevoir_par_article():
    """{article_id: quantité} restant à recevoir sur les commandes fournisseurs envoyées (les brouillons ne comptent pas)."""
    out = defaultdict(int)
    for l in LigneCF.objects.filter(cf__statut__in=CommandeFournisseur.OUVERTS):
        out[l.article_id] += l.reste
    return out


def manques_par_article():
    """{article_id: quantité} de reste à livrer client non couvert par le stock réservé."""
    out = defaultdict(int)
    for l in LigneCommande.objects.filter(commande__statut__in=STATUTS_OUVERTS, article__isnull=False):
        if l.manque:
            out[l.article_id] += l.manque
    return out


def propositions():
    """Articles à réapprovisionner : prévisionnel = disponible − manques clients + à recevoir.
    Si le prévisionnel passe sous le seuil d'alerte, on propose de remonter à 2 × seuil (au moins les manques),
    arrondi au conditionnement. Renvoie {fournisseur: [dict]}."""
    recevoir = a_recevoir_par_article()
    manques = manques_par_article()
    out = defaultdict(list)
    for a in Article.objects.filter(actif=True).select_related("stock", "fournisseur", "famille").order_by("ref"):
        dispo = a.stock.disponible if hasattr(a, "stock") else 0
        previsionnel = dispo - manques.get(a.id, 0) + recevoir.get(a.id, 0)
        if previsionnel >= a.seuil_alerte and manques.get(a.id, 0) <= recevoir.get(a.id, 0):
            continue
        cible = max(2 * a.seuil_alerte, 1)
        q = max(cible - previsionnel, 0)
        if q <= 0:
            continue
        pack = a.pack_size or 1
        q = -(-q // pack) * pack
        out[a.fournisseur].append({"article": a, "disponible": dispo, "manque": manques.get(a.id, 0), "a_recevoir": recevoir.get(a.id, 0),
                                   "previsionnel": previsionnel, "seuil": a.seuil_alerte, "quantite": q})
    return dict(out)


# --- commandes fournisseurs ---------------------------------------------------------------------------------------

@transaction.atomic
def creer_cf(fournisseur, utilisateur=None, lignes=()):
    """lignes : [(article, quantité, prix ou None)]."""
    cf = CommandeFournisseur.objects.create(fournisseur=fournisseur, cree_par=utilisateur)
    for article, q, prix in lignes:
        ajouter_ligne(cf, article, q, prix)
    return cf


@transaction.atomic
def ajouter_ligne(cf, article, quantite, prix=None):
    if not cf.modifiable:
        raise ErreurMetier("Commande fournisseur envoyée : non modifiable.")
    if quantite <= 0:
        raise ErreurMetier("La quantité doit être positive.")
    if prix is None:
        prix = article.prix_achat_ht
    if prix is None:
        raise ErreurMetier(f"{article.ref} : pas de prix d'achat connu, saisissez-le.")
    existante = cf.lignes.filter(article=article).first()
    if existante:
        existante.quantite += quantite
        existante.save()
        return existante
    n = (cf.lignes.aggregate(m=Max("numero"))["m"] or 0) + 1
    return LigneCF.objects.create(cf=cf, numero=n, article=article, ref_fournisseur=article.ref_fournisseur, designation=article.designation,
                                  quantite=quantite, prix_achat_ht=prix)


@transaction.atomic
def envoyer(cf, date=None):
    if not cf.modifiable:
        raise ErreurMetier("Commande déjà envoyée.")
    if not cf.lignes.exists():
        raise ErreurMetier("La commande n'a aucune ligne.")
    date = date or timezone.localdate()
    cf.statut = "envoyee"
    cf.date_commande = date
    cf.date_prevue = cf.date_prevue or date + datetime.timedelta(days=cf.fournisseur.delai_jours)
    cf.envoyee_le = timezone.now()
    cf.save()
    return cf


def _maj_statut(cf):
    lignes = list(cf.lignes.all())
    if all(l.reste == 0 for l in lignes):
        cf.statut = "soldee" if any(l.qte_soldee for l in lignes) else "recue"
    elif any(l.qte_recue for l in lignes):
        cf.statut = "partiellement_recue"
    cf.save(update_fields=["statut"])


@transaction.atomic
def recevoir(cf, quantites, utilisateur=None, date=None, bl_fournisseur="", commentaire="", maj_prix=True):
    """quantites : {id LigneCF: quantité reçue}. Entrée en stock (mouvement « réception » rattaché au n° de réception),
    réallocation aux commandes clients en attente, mise à jour du dernier prix d'achat."""
    cf = CommandeFournisseur.objects.select_for_update().get(pk=cf.pk)
    if cf.statut not in CommandeFournisseur.OUVERTS:
        raise ErreurMetier("Seule une commande envoyée (et pas entièrement reçue) peut être réceptionnée.")
    date = date or timezone.localdate()
    if date > timezone.localdate():
        raise ErreurMetier("La date de réception ne peut pas être dans le futur.")
    lignes = {l.id: l for l in cf.lignes.select_related("article").select_for_update(of=("self",))}
    a_recevoir = {lid: q for lid, q in quantites.items() if q}
    if not a_recevoir:
        raise ErreurMetier("Indiquez au moins une quantité reçue.")
    for lid, q in a_recevoir.items():
        l = lignes.get(lid)
        if l is None:
            raise ErreurMetier("Ligne inconnue.")
        if q < 0 or q > l.reste:
            raise ErreurMetier(f"{l.article.ref} : au plus {l.reste} à recevoir (sur-réception refusée : créez une autre commande).")
    rec = Reception.objects.create(cf=cf, date=date, bl_fournisseur=bl_fournisseur[:100], commentaire=commentaire[:300], utilisateur=utilisateur)
    servis = []
    for lid, q in a_recevoir.items():
        l = lignes[lid]
        LigneReception.objects.create(reception=rec, ligne_cf=l, quantite=q)
        _, s = stock.entree(l.article, q, utilisateur, f"Réception {rec.numero} ({cf.numero}, {cf.fournisseur})", type_="reception",
                            document=rec.numero)
        servis += s
        l.qte_recue += q
        l.save(update_fields=["qte_recue"])
        if maj_prix and l.prix_achat_ht and l.article.prix_achat_ht != l.prix_achat_ht.quantize(Decimal("0.01")):
            l.article.prix_achat_ht = l.prix_achat_ht.quantize(Decimal("0.01"))
            l.article.save()
    _maj_statut(cf)
    return rec, servis


@transaction.atomic
def solder(cf, motif, utilisateur=None):
    if cf.statut not in CommandeFournisseur.OUVERTS:
        raise ErreurMetier("Seule une commande envoyée non entièrement reçue peut être soldée.")
    if not motif.strip():
        raise ErreurMetier("Indiquez le motif.")
    for l in cf.lignes.all():
        if l.reste:
            l.qte_soldee += l.reste
            l.save(update_fields=["qte_soldee"])
    _maj_statut(cf)
    enregistrer(cf, "action", message=f"Reliquat fournisseur abandonné : {motif}")


@transaction.atomic
def annuler(cf, motif=""):
    if cf.statut not in ("brouillon", "envoyee") or cf.receptions.exists():
        raise ErreurMetier("Une commande déjà (partiellement) reçue ne s'annule pas : soldez-la.")
    cf.statut = "annulee"
    cf.save(update_fields=["statut"])
    if motif:
        enregistrer(cf, "action", message=f"Annulation : {motif}")


@transaction.atomic
def creer_depuis_propositions(fournisseur, quantites, utilisateur=None):
    """quantites : {article_id: quantité} choisies dans les propositions."""
    articles = Article.objects.in_bulk(list(quantites))
    lignes = [(articles[aid], q, None) for aid, q in quantites.items() if q > 0 and aid in articles]
    if not lignes:
        raise ErreurMetier("Aucune quantité à commander.")
    return creer_cf(fournisseur, utilisateur, lignes)
