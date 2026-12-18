import datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Q, Sum
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalogue.models import TAUX_TVA
from core.models import JournalAudit, Societe
from core.texte import lire_decimal
from core.vues import droit, paginer
from expeditions.models import BonLivraison
from facturation import services
from facturation.models import ExportComptable, Facture, Reglement
from tiers.models import Client
from ventes.services import ErreurMetier


def _date(v, defaut=None):
    try:
        return datetime.date.fromisoformat(v) if v else defaut
    except ValueError:
        raise ErreurMetier("Date invalide.")


def _montant(v):
    try:
        d = lire_decimal(v)
    except ValueError:
        raise ErreurMetier("Montant invalide.")
    if d is None:
        raise ErreurMetier("Montant obligatoire.")
    return d


@droit("voir_factures")
def a_facturer(request):
    groupes = services.bl_a_facturer()
    clients = sorted(groupes.items(), key=lambda x: x[0].raison_sociale)
    return render(request, "facturation/a_facturer.html", {"clients": [
        {"client": c, "bls": bls, "total": sum((m for _, m in bls), Decimal("0"))} for c, bls in clients]})


@droit("gerer_factures")
@require_POST
def creer(request):
    client = get_object_or_404(Client, pk=request.POST.get("client"))
    bls = BonLivraison.objects.filter(pk__in=request.POST.getlist("bl"))
    try:
        f = services.creer_facture(client, bls, request.user)
    except ErreurMetier as e:
        messages.error(request, str(e))
        return redirect("a_facturer")
    messages.success(request, f"Facture brouillon créée pour {client} : vérifiez puis validez (numérotation définitive).")
    return redirect("facture", pk=f.pk)


@droit("voir_factures")
def liste(request):
    qs = Facture.objects.select_related("client", "reglement")
    f = request.GET
    if f.get("type"):
        qs = qs.filter(type=f["type"])
    if f.get("statut"):
        qs = qs.filter(statut=f["statut"])
    if f.get("client"):
        qs = qs.filter(client_id=f["client"])
    if f.get("q"):
        qs = qs.filter(Q(numero__icontains=f["q"]) | Q(client__raison_sociale__icontains=f["q"]) | Q(references__icontains=f["q"]))
    if f.get("du"):
        qs = qs.filter(date_facture__gte=f["du"])
    if f.get("au"):
        qs = qs.filter(date_facture__lte=f["au"])
    if f.get("retard"):
        qs = qs.filter(statut="emise", type="facture", date_echeance__lt=timezone.localdate())
    totaux = qs.exclude(statut="brouillon").aggregate(ht=Sum("total_ht"), ttc=Sum("total_ttc"))
    return render(request, "facturation/liste.html", {
        "page": paginer(request, qs), "statuts": Facture.STATUTS, "types": Facture.TYPES, "totaux": totaux,
        "clients": Client.objects.filter(factures__isnull=False).distinct().order_by("raison_sociale")})


@droit("voir_factures")
def fiche(request, pk):
    f = get_object_or_404(Facture.objects.select_related("client", "facture_origine", "valide_par", "cree_par"), pk=pk)
    peut = request.user.has_perm("core.gerer_factures")
    if request.method == "POST":
        if not peut:
            messages.error(request, "Votre rôle ne permet pas de modifier les factures.")
            return redirect("facture", pk=pk)
        action = request.POST.get("action")
        try:
            if action == "ligne_libre":
                services.ajouter_ligne_libre(f, request.POST.get("designation", ""), int(request.POST.get("quantite") or 1),
                                             _montant(request.POST.get("prix")), Decimal(request.POST.get("taux_tva", "20.00")))
                messages.success(request, "Ligne ajoutée.")
            elif action == "supprimer_ligne":
                services.supprimer_ligne(f, get_object_or_404(f.lignes, pk=request.POST.get("ligne")))
                messages.success(request, "Ligne supprimée.")
            elif action == "commentaire":
                if not f.modifiable:
                    raise ErreurMetier("Document validé : non modifiable.")
                f.commentaire = request.POST.get("commentaire", "")
                f.save(update_fields=["commentaire"])
                messages.success(request, "Commentaire enregistré.")
            elif action == "valider":
                f = services.valider(f, request.user, _date(request.POST.get("date"), timezone.localdate()))
                messages.success(request, f"{f.get_type_display()} {f.numero} validé(e) : numérotation définitive, plus aucune modification possible.")
            elif action == "supprimer":
                services.supprimer_brouillon(f)
                messages.success(request, "Brouillon supprimé.")
                return redirect("factures")
            elif action == "reglement":
                services.enregistrer_reglement(f, _date(request.POST.get("date"), timezone.localdate()), _montant(request.POST.get("montant")),
                                               request.POST.get("mode", "virement"), request.POST.get("reference", ""), request.user)
                messages.success(request, f"Règlement enregistré : {f.numero} est réglé(e).")
            elif action == "annuler_reglement":
                services.annuler_reglement(f.reglement, request.POST.get("motif", ""), request.user)
                messages.success(request, "Règlement annulé : la facture redevient à régler.")
            else:
                messages.error(request, "Action inconnue.")
        except (ErreurMetier, ValueError, InvalidOperation) as e:
            messages.error(request, str(e))
        return redirect("facture", pk=pk)
    historique = JournalAudit.objects.filter(Q(objet_type="Facture", objet_id=str(pk)) | Q(parent_type="Facture", parent_id=str(pk)))[:40]
    return render(request, "facturation/fiche.html", {
        "f": f, "lignes": f.lignes_triees().select_related("ligne_origine"), "peut": peut, "taux_tva": TAUX_TVA,
        "aujourd_hui": timezone.localdate(), "modes": Reglement.MODES, "historique": historique,
        "avoirs": f.avoirs.all(), "reglement": getattr(f, "reglement", None)})


@droit("gerer_factures")
def avoir(request, pk):
    f = get_object_or_404(Facture, pk=pk, type="facture")
    lignes = list(f.lignes_triees().prefetch_related("lignes_avoir"))
    if request.method == "POST":
        try:
            quantites = {}
            for l in lignes:
                v = request.POST.get(f"q-{l.pk}") or "0"
                quantites[l.pk] = int(v)
            geste = None
            if request.POST.get("geste_montant"):
                geste = (request.POST.get("geste_designation") or "Geste commercial", _montant(request.POST["geste_montant"]),
                         Decimal(request.POST.get("geste_tva", "20.00")))
            a = services.creer_avoir(f, quantites, request.POST.get("motif", ""), request.user,
                                     remise_en_stock=bool(request.POST.get("remise_en_stock")), geste=geste)
            messages.success(request, "Avoir brouillon créé : vérifiez puis validez.")
            return redirect("facture", pk=a.pk)
        except (ErreurMetier, ValueError, InvalidOperation) as e:
            messages.error(request, str(e))
    return render(request, "facturation/avoir.html", {"f": f, "lignes": lignes, "taux_tva": TAUX_TVA})


@droit("voir_factures")
def pdf(request, pk):
    from weasyprint import HTML

    f = get_object_or_404(Facture.objects.select_related("client", "facture_origine"), pk=pk)
    html = render_to_string("pdf/facture.html", {"f": f, "lignes": f.lignes_triees(), "societe": Societe.get(),
                                                 "brouillon": f.statut == "brouillon"}, request=request)
    resp = HttpResponse(HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf(), content_type="application/pdf")
    nom = f.numero or f"brouillon-{f.pk}"
    resp["Content-Disposition"] = f'inline; filename="{nom}.pdf"'
    return resp


def soldes_clients(factures=None):
    """Solde par client à partir des documents émis non soldés : dû (reste des factures), échu, crédit (avoirs à rembourser)."""
    if factures is None:
        factures = Facture.objects.filter(statut="emise").select_related("client")
    par_client = {}
    for f in factures:
        d = par_client.setdefault(f.client, {"client": f.client, "du": Decimal("0"), "echu": Decimal("0"), "credit": Decimal("0"),
                                             "solde": Decimal("0"), "nb": 0, "max_retard": 0})
        d["nb"] += 1
        if f.est_avoir:
            d["credit"] += f.reste_a_payer
        else:
            d["du"] += f.reste_a_payer
            if f.en_retard:
                d["echu"] += f.reste_a_payer
                d["max_retard"] = max(d["max_retard"], f.jours_retard)
        d["solde"] = d["du"] - d["credit"]
    return par_client


@droit("voir_factures")
def impayes(request):
    qs = Facture.objects.filter(statut="emise").select_related("client", "facture_origine").order_by("date_echeance", "numero")
    if request.GET.get("retard"):
        qs = qs.filter(type="facture", date_echeance__lt=timezone.localdate())
    factures = list(qs)
    par_client = soldes_clients(factures)
    tranches = {"non échu": Decimal("0"), "1 à 30 j": Decimal("0"), "31 à 60 j": Decimal("0"), "plus de 60 j": Decimal("0")}
    credits = Decimal("0")
    for f in factures:
        if f.est_avoir:
            credits += f.reste_a_payer
            continue
        j = f.jours_retard
        cle = "non échu" if j == 0 else "1 à 30 j" if j <= 30 else "31 à 60 j" if j <= 60 else "plus de 60 j"
        tranches[cle] += f.reste_a_payer
    return render(request, "facturation/impayes.html", {
        "factures": factures, "clients": sorted(par_client.values(), key=lambda d: (-d["echu"], -d["solde"])), "tranches": tranches,
        "credits": credits, "total": sum((f.solde_signe for f in factures), Decimal("0"))})


@droit("voir_factures")
def reglements(request):
    qs = Reglement.objects.select_related("facture", "facture__client", "saisi_par")
    if request.GET.get("du"):
        qs = qs.filter(date__gte=request.GET["du"])
    if request.GET.get("au"):
        qs = qs.filter(date__lte=request.GET["au"])
    if request.GET.get("mode"):
        qs = qs.filter(mode=request.GET["mode"])
    return render(request, "facturation/reglements.html", {"page": paginer(request, qs), "modes": Reglement.MODES,
                                                           "total": qs.aggregate(t=Sum("montant"))["t"]})


@droit("gerer_factures")
def export(request):
    aujourd_hui = timezone.localdate()
    if request.method == "POST":
        try:
            du = _date(request.POST.get("du"))
            au = _date(request.POST.get("au"))
            if not du or not au or du > au:
                raise ErreurMetier("Période invalide.")
            exp, contenu = services.exporter(request.POST.get("journal"), du, au, request.user, bool(request.POST.get("deja_exportes")))
            resp = HttpResponse(contenu, content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{exp.fichier.name.rsplit("/", 1)[-1]}"'
            return resp
        except ErreurMetier as e:
            messages.error(request, str(e))
    return render(request, "facturation/export.html", {
        "exports": ExportComptable.objects.select_related("utilisateur")[:20], "journaux": ExportComptable.JOURNAUX,
        "du": aujourd_hui.replace(day=1), "au": aujourd_hui, "societe": Societe.get()})


@droit("gerer_factures")
def export_fichier(request, pk):
    exp = get_object_or_404(ExportComptable, pk=pk)
    return FileResponse(exp.fichier.open("rb"), as_attachment=True, filename=exp.fichier.name.rsplit("/", 1)[-1])
