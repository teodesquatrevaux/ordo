"""Facturation : factures et avoirs, numérotation continue, règlements, statuts commande, export comptable.

Règles :
- une facture regroupe un ou plusieurs BL expédiés d'un même client ; chaque ligne de BL n'est facturée qu'une fois ;
- brouillon modifiable et supprimable, sans numéro ; à la validation : numéro continu et chronologique par série
  (FA-AAAA-NNNNN, AV-AAAA-NNNNN), informations client figées, échéance calculée ; ensuite plus aucune modification :
  toute correction passe par un avoir ;
- un règlement = une facture, pour son montant TTC exact.
"""
import csv
import io
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from core.audit import enregistrer
from core.models import Sequence, Societe
from expeditions.models import LigneBL
from facturation.models import ExportComptable, Facture, LigneFacture, Reglement, date_echeance
from ventes.models import Commande
from ventes.services import ErreurMetier

DEUX = Decimal("0.01")
ZERO = Decimal("0")


def arrondi(x):
    return Decimal(x).quantize(DEUX, ROUND_HALF_UP)


# --- calculs ----------------------------------------------------------------------------------------------------

def calculer_totaux(facture):
    """Montant HT par ligne arrondi au centime ; TVA calculée par taux sur la base HT de ce taux (arrondie)."""
    bases = defaultdict(lambda: ZERO)
    total_ht = ZERO
    for l in facture.lignes.all():
        m = arrondi(l.prix_unitaire_ht * l.quantite)
        if m != l.montant_ht:
            l.montant_ht = m
            l.save(update_fields=["montant_ht"])
        bases[l.taux_tva] += m
        total_ht += m
    details, total_tva = [], ZERO
    for taux in sorted(bases, reverse=True):
        tva = arrondi(bases[taux] * taux / 100)
        total_tva += tva
        details.append({"taux": str(taux), "base": str(bases[taux]), "tva": str(tva)})
    facture.total_ht = total_ht
    facture.total_tva = total_tva
    facture.total_ttc = total_ht + total_tva
    facture.details_tva = details
    facture.save(update_fields=["total_ht", "total_tva", "total_ttc", "details_tva"])
    return facture


def lignes_bl_a_facturer(client=None):
    qs = (LigneBL.objects.filter(bl__statut="expedie", quantite__gt=0, lignes_facture__isnull=True)
          .select_related("bl", "bl__commande", "bl__commande__client", "ligne_commande", "ligne_commande__article"))
    if client is not None:
        qs = qs.filter(bl__commande__client=client)
    return qs.order_by("bl__date_expedition", "bl_id", "ligne_commande__numero")


def bl_a_facturer():
    """{client: [(bl, montant HT estimé)]} des BL expédiés non (entièrement) facturés."""
    out = defaultdict(dict)
    for lbl in lignes_bl_a_facturer():
        bl = lbl.bl
        client = bl.commande.client
        montant = arrondi((lbl.ligne_commande.prix_unitaire_ht or ZERO) * lbl.quantite)
        out[client][bl] = out[client].get(bl, ZERO) + montant
    return {c: sorted(d.items(), key=lambda x: (x[0].date_expedition, x[0].id)) for c, d in out.items()}


# --- factures ---------------------------------------------------------------------------------------------------

@transaction.atomic
def creer_facture(client, bls, utilisateur=None):
    bls = list(bls)
    if not bls:
        raise ErreurMetier("Choisissez au moins un BL.")
    lignes = list(lignes_bl_a_facturer(client).filter(bl__in=bls).select_for_update(of=("self",)))
    if any(b.commande.client_id != client.id for b in bls):
        raise ErreurMetier("Tous les BL d'une facture doivent concerner le même client.")
    if not lignes:
        raise ErreurMetier("Ces BL sont déjà facturés ou ne contiennent aucune quantité expédiée.")
    f = Facture.objects.create(type="facture", client=client, cree_par=utilisateur)
    for i, lbl in enumerate(lignes, 1):
        lc = lbl.ligne_commande
        LigneFacture.objects.create(
            facture=f, ordre=i, ligne_bl=lbl, ligne_commande=lc, article=lc.article, ref=lc.article.ref if lc.article else "",
            designation=lc.designation, quantite=lbl.quantite, prix_unitaire_ht=lc.prix_unitaire_ht or ZERO,
            taux_tva=lc.taux_tva, montant_ht=ZERO, bl_numero=lbl.bl.numero)
    return calculer_totaux(f)


@transaction.atomic
def ajouter_ligne_libre(facture, designation, quantite, prix_unitaire_ht, taux_tva):
    """Ligne hors article (frais de port, emballage…) ou ligne de geste commercial sur un avoir."""
    if not facture.modifiable:
        raise ErreurMetier("Document validé : non modifiable.")
    if not designation.strip() or quantite <= 0 or prix_unitaire_ht < 0:
        raise ErreurMetier("Désignation, quantité positive et prix unitaire sont obligatoires.")
    ordre = (facture.lignes.aggregate(m=Max("ordre"))["m"] or 0) + 1
    LigneFacture.objects.create(facture=facture, ordre=ordre, designation=designation.strip()[:300], quantite=quantite,
                                prix_unitaire_ht=prix_unitaire_ht, taux_tva=taux_tva, montant_ht=ZERO)
    return calculer_totaux(facture)


@transaction.atomic
def supprimer_ligne(facture, ligne):
    if not facture.modifiable:
        raise ErreurMetier("Document validé : non modifiable.")
    ligne.delete()
    return calculer_totaux(facture)


@transaction.atomic
def supprimer_brouillon(facture):
    if not facture.modifiable:
        raise ErreurMetier("Un document validé ne se supprime pas : établissez un avoir.")
    enregistrer(facture, "suppression", message="Brouillon supprimé")
    facture.delete()


def _figer_client(facture):
    c = facture.client
    adr = c.adresse_facturation
    facture.client_code = c.code
    facture.client_raison_sociale = c.raison_sociale
    facture.client_adresse = "\n".join(adr.lignes()) if adr else ""
    facture.client_siren = (c.siret or "")[:9]
    facture.client_tva_intra = c.tva_intra
    cond = c.condition_paiement
    from core.models import ConditionPaiement
    cond = cond or ConditionPaiement.defaut()
    return cond


@transaction.atomic
def valider(facture, utilisateur=None, date=None):
    """Numérotation définitive, informations figées, échéance ; mise à jour des quantités facturées et statuts."""
    facture = Facture.objects.select_for_update().get(pk=facture.pk)
    if not facture.modifiable:
        raise ErreurMetier("Document déjà validé.")
    if not facture.lignes.exists():
        raise ErreurMetier("Le document n'a aucune ligne.")
    facture = calculer_totaux(facture)
    if facture.total_ht <= 0:
        raise ErreurMetier("Le total HT doit être positif.")
    date = date or timezone.localdate()
    if date > timezone.localdate():
        raise ErreurMetier("La date ne peut pas être dans le futur.")
    code = "AV" if facture.est_avoir else "FA"
    derniere = (Facture.objects.select_for_update().filter(type=facture.type).exclude(statut="brouillon")
                .aggregate(d=Max("date_facture"))["d"])
    if derniere and date < derniere:
        raise ErreurMetier(f"Numérotation chronologique : la date ne peut pas être antérieure au dernier document émis ({derniere:%d/%m/%Y}).")
    if facture.est_avoir:
        origine = facture.facture_origine
        deja = sum((a.total_ttc for a in origine.avoirs.exclude(statut="brouillon").exclude(pk=facture.pk)), ZERO)
        if facture.total_ttc + deja > origine.total_ttc:
            raise ErreurMetier(f"Le total des avoirs ({facture.total_ttc + deja} € TTC) dépasserait la facture {origine.numero} ({origine.total_ttc} € TTC).")
        for l in facture.lignes.select_related("ligne_origine"):
            if l.ligne_origine and l.quantite > l.ligne_origine.quantite - sum(
                    x.quantite for x in l.ligne_origine.lignes_avoir.exclude(pk=l.pk).exclude(facture__statut="brouillon")):
                raise ErreurMetier(f"{l.ref} : quantité créditée supérieure à la quantité facturée restante.")
    cond = _figer_client(facture)
    facture.numero = Sequence.suivant(code, date.year)
    facture.date_facture = date
    facture.statut = "emise"
    if facture.est_avoir:
        facture.date_echeance = date
        facture.condition_paiement = "Avoir : remboursement ou imputation"
    else:
        facture.date_echeance = date_echeance(date, cond.jours, cond.fin_de_mois) if cond else date
        facture.condition_paiement = cond.libelle if cond else "Comptant"
        facture.condition_jours = cond.jours if cond else 0
        facture.condition_fin_de_mois = cond.fin_de_mois if cond else False
    lignes = list(facture.lignes.select_related("ligne_bl__bl", "ligne_commande__commande"))
    if not facture.est_avoir:
        bls = sorted({l.ligne_bl.bl for l in lignes if l.ligne_bl}, key=lambda b: b.id)
        cmds = sorted({l.ligne_commande.commande for l in lignes if l.ligne_commande}, key=lambda c: c.id)
        facture.references = "\n".join(
            [f"Commande {c.numero}" + (f" (votre réf. {c.ref_client} du {c.date_commande:%d/%m/%Y})" if c.ref_client else "") for c in cmds]
            + [f"Livraison {b.numero} du {b.date_expedition:%d/%m/%Y}" for b in bls])
        facture.adresse_livraison = bls[0].adresse_livraison if bls else ""
    else:
        o = facture.facture_origine
        facture.references = f"Avoir sur la facture {o.numero} du {o.date_facture:%d/%m/%Y}"
        facture.adresse_livraison = o.adresse_livraison
    facture.valide_par = utilisateur
    facture.validee_le = timezone.now()
    facture.save()
    commandes = set()
    for l in lignes:
        if l.ligne_commande and not facture.est_avoir:
            lc = l.ligne_commande
            lc.qte_facturee += l.quantite
            lc.save(update_fields=["qte_facturee"])
            commandes.add(lc.commande_id)
    if facture.est_avoir and facture.remise_en_stock:
        from stock.services import entree
        for l in lignes:
            if l.article_id and l.quantite > 0:
                entree(l.article, l.quantite, utilisateur, f"Retour client, avoir {facture.numero}", type_="retour", document=facture.numero)
    if facture.est_avoir:
        imputer_avoir(facture, utilisateur)
    for cid in commandes:
        maj_statut_commande(Commande.objects.get(pk=cid))
    return facture


def imputer_avoir(avoir, utilisateur=None):
    """Avoir validé sur une facture pas encore réglée : imputé sur elle (il diminue son reste à payer) et soldé.
    Si la facture est couverte en totalité, elle passe « réglée » sans règlement.
    Sur une facture déjà réglée, l'avoir reste un crédit client (« avoir à rembourser »)."""
    origine = Facture.objects.select_for_update().get(pk=avoir.facture_origine_id)
    if origine.statut != "emise":
        enregistrer(avoir, "action", message=f"Facture {origine.numero} déjà réglée : avoir à rembourser au client")
        return False
    avoir.impute = True
    avoir.statut = "reglee"
    avoir.save(update_fields=["impute", "statut"])
    enregistrer(origine, "action", message=f"Avoir {avoir.numero} imputé : {avoir.total_ttc} € déduits, reste à payer {origine.reste_a_payer} €")
    if origine.reste_a_payer <= 0:
        origine.statut = "reglee"
        origine.save(update_fields=["statut"])
        for c in commandes_de(origine):
            maj_statut_commande(c)
    return True


# --- avoirs -----------------------------------------------------------------------------------------------------

@transaction.atomic
def creer_avoir(facture, quantites, motif, utilisateur=None, remise_en_stock=False, geste=None):
    """quantites : {id LigneFacture d'origine: quantité à créditer} ; geste : (désignation, montant HT, taux TVA)."""
    if facture.est_avoir or facture.statut == "brouillon":
        raise ErreurMetier("Un avoir se crée sur une facture validée.")
    if not motif.strip():
        raise ErreurMetier("Le motif de l'avoir est obligatoire.")
    avoir = Facture.objects.create(type="avoir", client=facture.client, facture_origine=facture, motif=motif.strip()[:300],
                                   remise_en_stock=remise_en_stock, cree_par=utilisateur)
    ordre = 0
    for lo in facture.lignes_triees():
        q = quantites.get(lo.id, 0)
        if not q:
            continue
        if q < 0 or q > lo.quantite_creditable:
            raise ErreurMetier(f"{lo.ref or lo.designation} : au plus {lo.quantite_creditable} à créditer.")
        ordre += 1
        LigneFacture.objects.create(facture=avoir, ordre=ordre, ligne_origine=lo, ligne_commande=lo.ligne_commande, article=lo.article,
                                    ref=lo.ref, designation=lo.designation, quantite=q, prix_unitaire_ht=lo.prix_unitaire_ht,
                                    taux_tva=lo.taux_tva, montant_ht=ZERO, bl_numero=lo.bl_numero)
    if geste:
        designation, montant, taux = geste
        if montant and montant > 0:
            ordre += 1
            LigneFacture.objects.create(facture=avoir, ordre=ordre, designation=designation or "Geste commercial", quantite=1,
                                        prix_unitaire_ht=montant, taux_tva=taux, montant_ht=ZERO)
    if not avoir.lignes.exists():
        raise ErreurMetier("Indiquez au moins une quantité à créditer ou un montant de geste commercial.")
    return calculer_totaux(avoir)


# --- règlements -------------------------------------------------------------------------------------------------

@transaction.atomic
def enregistrer_reglement(facture, date, montant, mode, reference="", utilisateur=None):
    facture = Facture.objects.select_for_update().get(pk=facture.pk)
    if facture.statut != "emise":
        raise ErreurMetier("Seule une facture émise et non réglée peut recevoir un règlement.")
    attendu = facture.reste_a_payer
    if montant != attendu:
        detail = f" (TTC {facture.total_ttc} € − avoirs imputés {facture.avoirs_imputes_ttc} €)" if facture.avoirs_imputes_ttc else ""
        raise ErreurMetier(f"Un règlement solde le reste dû en totalité : montant attendu {attendu} €{detail} "
                           "(règlements partiels non gérés).")
    if date < facture.date_facture:
        raise ErreurMetier("Le règlement ne peut pas précéder la facture.")
    if date > timezone.localdate():
        raise ErreurMetier("La date de règlement ne peut pas être dans le futur.")
    r = Reglement.objects.create(facture=facture, date=date, montant=montant, mode=mode, reference=reference[:100], saisi_par=utilisateur)
    facture.statut = "reglee"
    facture.save(update_fields=["statut"])
    for c in commandes_de(facture):
        maj_statut_commande(c)
    return r


@transaction.atomic
def annuler_reglement(reglement, motif, utilisateur=None):
    if not motif.strip():
        raise ErreurMetier("Indiquez le motif (ex. chèque impayé, erreur de saisie).")
    if reglement.exporte_le:
        raise ErreurMetier("Ce règlement a été exporté en comptabilité : passez une écriture de contre-passation.")
    facture = reglement.facture
    enregistrer(facture, "action", message=f"Règlement de {reglement.montant} € du {reglement.date:%d/%m/%Y} annulé : {motif}")
    reglement.delete()
    facture.statut = "emise"
    facture.save(update_fields=["statut"])
    # les avoirs émis après le règlement (crédits non remboursés) redeviennent imputables sur la facture
    if not facture.est_avoir:
        for a in facture.avoirs.filter(statut="emise", impute=False):
            imputer_avoir(a, utilisateur)
    for c in commandes_de(facture):
        maj_statut_commande(c)


# --- statuts de commande ----------------------------------------------------------------------------------------

def commandes_de(facture):
    ids = facture.lignes.exclude(ligne_commande=None).values_list("ligne_commande__commande_id", flat=True).distinct()
    return list(Commande.objects.filter(pk__in=ids))


def maj_statut_commande(commande):
    """Une fois la commande expédiée : partiellement facturée → facturée → soldée (factures réglées).
    Tant qu'elle n'est pas entièrement expédiée, le statut logistique prime."""
    commande = Commande.objects.get(pk=commande.pk)
    if commande.statut not in ("expediee", "partiellement_facturee", "facturee", "soldee"):
        return commande
    lignes = list(commande.lignes.all())
    livre = [l for l in lignes if l.qte_livree > 0]
    if livre and all(l.qte_facturee >= l.qte_livree for l in livre):
        factures = Facture.objects.filter(type="facture", lignes__ligne_commande__commande=commande).exclude(statut="brouillon").distinct()
        nouveau = "soldee" if factures and all(f.statut == "reglee" for f in factures) else "facturee"
    elif any(l.qte_facturee for l in lignes):
        nouveau = "partiellement_facturee"
    else:
        nouveau = "expediee"
    if nouveau != commande.statut:
        commande.statut = nouveau
        commande.save(update_fields=["statut", "modifie_le"])
    return commande


# --- export comptable -------------------------------------------------------------------------------------------

COLONNES_EXPORT = ["date", "journal", "compte", "compte_auxiliaire", "piece", "libelle", "debit", "credit", "echeance"]


def _fr(m):
    return f"{m:.2f}".replace(".", ",") if m else ""


def _compte_tva(societe, taux):
    comptes = {Decimal("20"): societe.compte_tva_20, Decimal("10"): societe.compte_tva_10, Decimal("5.5"): societe.compte_tva_55}
    return comptes.get(Decimal(str(taux)), societe.compte_tva_20)


def ecritures_ventes(factures, societe):
    for f in factures:
        sens = f.signe  # facture : client au débit ; avoir : au crédit
        if f.est_avoir and f.facture_origine_id:
            o = f.facture_origine
            libelle = f"Avoir {f.numero} sur {o.numero} du {o.date_facture:%d/%m/%Y} {f.client_raison_sociale}"[:80]
        else:
            libelle = f"Facture {f.numero} {f.client_raison_sociale}"[:80]
        base = {"date": f.date_facture.strftime("%d/%m/%Y"), "journal": societe.journal_ventes, "piece": f.numero,
                "libelle": libelle, "echeance": f.date_echeance.strftime("%d/%m/%Y") if f.date_echeance else ""}
        yield {**base, "compte": societe.compte_clients, "compte_auxiliaire": f.client_code,
               "debit": f.total_ttc if sens > 0 else ZERO, "credit": f.total_ttc if sens < 0 else ZERO}
        for d in f.details_tva:
            b, t = Decimal(d["base"]), Decimal(d["tva"])
            yield {**base, "compte": societe.compte_ventes, "compte_auxiliaire": "", "echeance": "",
                   "debit": b if sens < 0 else ZERO, "credit": b if sens > 0 else ZERO}
            if t:
                yield {**base, "compte": _compte_tva(societe, d["taux"]), "compte_auxiliaire": "", "echeance": "",
                       "debit": t if sens < 0 else ZERO, "credit": t if sens > 0 else ZERO}


def ecritures_reglements(reglements, societe):
    for r in reglements:
        f = r.facture
        sens = f.signe  # encaissement d'une facture : banque au débit ; remboursement d'un avoir : au crédit
        base = {"date": r.date.strftime("%d/%m/%Y"), "journal": societe.journal_banque, "piece": f.numero,
                "libelle": (f"{'Remboursement avoir' if f.est_avoir else 'Règlement'} {f.numero} {f.client_raison_sociale} "
                            f"{r.get_mode_display()}")[:80], "echeance": ""}
        compte_tresorerie = societe.compte_clients if r.mode == "compensation" else societe.compte_banque
        aux_tresorerie = f.client_code if r.mode == "compensation" else ""
        yield {**base, "compte": compte_tresorerie, "compte_auxiliaire": aux_tresorerie,
               "debit": r.montant if sens > 0 else ZERO, "credit": r.montant if sens < 0 else ZERO}
        yield {**base, "compte": societe.compte_clients, "compte_auxiliaire": f.client_code,
               "debit": r.montant if sens < 0 else ZERO, "credit": r.montant if sens > 0 else ZERO}


@transaction.atomic
def exporter(journal, du, au, utilisateur=None, deja_exportes=False):
    """Fichier CSV (séparateur ;, virgule décimale, UTF-8 BOM) ; marque les pièces exportées."""
    societe = Societe.get()
    if journal == "ventes":
        pieces = (Facture.objects.exclude(statut="brouillon").filter(date_facture__range=(du, au)).select_related("facture_origine")
                  .order_by("date_facture", "numero"))
        if not deja_exportes:
            pieces = pieces.filter(exportee_le__isnull=True)
        pieces = list(pieces)
        lignes = list(ecritures_ventes(pieces, societe))
    elif journal == "reglements":
        pieces = Reglement.objects.select_related("facture").filter(date__range=(du, au)).order_by("date", "id")
        if not deja_exportes:
            pieces = pieces.filter(exporte_le__isnull=True)
        pieces = list(pieces)
        lignes = list(ecritures_reglements(pieces, societe))
    else:
        raise ErreurMetier("Journal inconnu.")
    if not pieces:
        raise ErreurMetier("Aucune pièce à exporter sur cette période.")
    debit = sum((l["debit"] for l in lignes), ZERO)
    credit = sum((l["credit"] for l in lignes), ZERO)
    if debit != credit:  # garde-fou : un export déséquilibré ne doit jamais sortir
        raise ErreurMetier(f"Export déséquilibré (débit {debit} ≠ crédit {credit}) : contactez l'administrateur.")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(COLONNES_EXPORT)
    for l in lignes:
        w.writerow([l["date"], l["journal"], l["compte"], l["compte_auxiliaire"], l["piece"], l["libelle"], _fr(l["debit"]), _fr(l["credit"]), l["echeance"]])
    contenu = ("\ufeff" + buf.getvalue()).encode("utf-8")
    maintenant = timezone.now()
    for p in pieces:
        if journal == "ventes":
            Facture.objects.filter(pk=p.pk).update(exportee_le=maintenant)
        else:
            Reglement.objects.filter(pk=p.pk).update(exporte_le=maintenant)
    exp = ExportComptable(utilisateur=utilisateur, journal=journal, du=du, au=au, nb_pieces=len(pieces), total_debit=debit)
    exp.fichier.save(f"export_{journal}_{du:%Y%m%d}_{au:%Y%m%d}_{maintenant:%H%M%S}.csv", ContentFile(contenu), save=False)
    exp.save()
    return exp, contenu
