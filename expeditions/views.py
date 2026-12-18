import datetime

from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import Societe
from core.vues import droit, paginer
from expeditions import services
from expeditions.models import BonLivraison
from stock.services import STATUTS_OUVERTS
from ventes.models import Commande, LigneCommande
from ventes.services import ErreurMetier
from ventes.views import url_suivante


@droit("gerer_expeditions", "voir_commandes")
def a_expedier(request):
    """Commandes à préparer ou partiellement expédiées, avec leur couverture par le stock."""
    commandes = (Commande.objects.filter(statut__in=STATUTS_OUVERTS + ("en_preparation",))
                 .select_related("client").prefetch_related("lignes", "bons_livraison")
                 .order_by("date_livraison", "confirmee_le", "id"))
    aujourd_hui = timezone.localdate()
    lignes_tableau = []
    for c in commandes:
        lignes = list(c.lignes.all())
        reste = sum(l.reliquat for l in lignes)
        if reste == 0:
            continue
        couvert = sum(min(l.reliquat, l.qte_reservee) for l in lignes)
        etat = "complete" if couvert == reste else ("partielle" if couvert else "attente")
        bl = next((b for b in c.bons_livraison.all() if b.statut == "preparation"), None)
        if request.GET.get("etat") and request.GET["etat"] != etat:
            continue
        lignes_tableau.append({"commande": c, "reste": reste, "couvert": couvert, "etat": etat, "bl": bl,
                               "retard": bool(c.date_livraison and c.date_livraison < aujourd_hui)})
    return render(request, "expeditions/a_expedier.html", {"lignes": lignes_tableau, "aujourd_hui": aujourd_hui})


@droit("gerer_expeditions", "voir_commandes")
def reliquats(request):
    lignes = (LigneCommande.objects.filter(commande__statut__in=STATUTS_OUVERTS + ("en_preparation",))
              .select_related("commande", "commande__client", "article", "article__stock")
              .order_by("article__ref", "commande__date_livraison"))
    lignes = [l for l in lignes if l.reliquat > 0 and (l.qte_livree > 0 or l.manque > 0)]
    return render(request, "expeditions/reliquats.html", {"lignes": lignes})


@droit("gerer_expeditions")
@require_POST
def creer(request, commande_pk):
    commande = get_object_or_404(Commande, pk=commande_pk)
    try:
        bl = services.creer_bl(commande, request.user)
    except ErreurMetier as e:
        messages.error(request, str(e))
        return redirect(url_suivante(request, "a_expedier"))
    messages.success(request, f"{bl.numero} créé en préparation : ajustez les quantités puis validez l'expédition.")
    return redirect("bl", pk=bl.pk)


@droit("gerer_expeditions", "voir_commandes")
def liste(request):
    qs = BonLivraison.objects.select_related("commande", "commande__client").prefetch_related("lignes")
    f = request.GET
    if f.get("statut"):
        qs = qs.filter(statut=f["statut"])
    if f.get("q"):
        qs = qs.filter(Q(numero__icontains=f["q"]) | Q(commande__numero__icontains=f["q"]) | Q(commande__client__raison_sociale__icontains=f["q"])
                       | Q(numero_suivi__icontains=f["q"]))
    if f.get("du"):
        qs = qs.filter(date_expedition__gte=f["du"])
    if f.get("au"):
        qs = qs.filter(date_expedition__lte=f["au"])
    return render(request, "expeditions/liste.html", {"page": paginer(request, qs), "statuts": BonLivraison.STATUTS})


@droit("gerer_expeditions", "voir_commandes")
def fiche(request, pk):
    bl = get_object_or_404(BonLivraison.objects.select_related("commande", "commande__client", "cree_par", "expedie_par"), pk=pk)
    peut = request.user.has_perm("core.gerer_expeditions") and bl.statut == "preparation"
    if request.method == "POST":
        if not peut:
            messages.error(request, "Ce BL n'est pas modifiable.")
            return redirect("bl", pk=pk)
        action = request.POST.get("action", "enregistrer")
        try:
            if action == "annuler":
                services.annuler_bl(bl)
                messages.success(request, f"{bl.numero} annulé : la commande redevient à expédier.")
                return redirect("bl", pk=pk)
            quantites = {}
            for cle, val in request.POST.items():
                if cle.startswith("q-"):
                    try:
                        quantites[int(cle[2:])] = int(val or 0)
                    except ValueError:
                        raise ErreurMetier("Quantité invalide.")
            services.modifier_quantites(bl, quantites)
            bl.transporteur = request.POST.get("transporteur", "")[:100]
            bl.numero_suivi = request.POST.get("numero_suivi", "")[:100]
            bl.commentaire = request.POST.get("commentaire", "")
            try:
                bl.nb_colis = max(int(request.POST.get("nb_colis") or 1), 1)
                poids = (request.POST.get("poids_kg") or "").replace(",", ".").strip()
                bl.poids_kg = poids or None
            except ValueError:
                raise ErreurMetier("Nombre de colis invalide.")
            bl.save()
            if action in ("expedier", "expedier_force"):
                d = request.POST.get("date_expedition")
                date_exp = datetime.date.fromisoformat(d) if d else None
                services.expedier(bl, request.user, date_exp, forcer=(action == "expedier_force"))
                bl.refresh_from_db()
                c = bl.commande
                c.refresh_from_db()
                msg = f"{bl.numero} expédié, stock sorti. Commande {c.numero} : {c.get_statut_display().lower()}."
                messages.success(request, msg)
            else:
                messages.success(request, "BL enregistré.")
        except services.AvertissementPriorite as e:
            messages.warning(request, f"Expédition non validée. {e} Ajustez les quantités ou confirmez avec « Valider quand même ».")
        except (ErreurMetier, ValueError) as e:
            messages.error(request, str(e))
        return redirect("bl", pk=pk)
    lignes = list(bl.lignes_triees())
    conflits = services.conflits_priorite(bl) if bl.statut == "preparation" else []
    return render(request, "expeditions/fiche.html", {"bl": bl, "lignes": lignes, "peut": peut, "aujourd_hui": timezone.localdate(),
                                                      "conflits": conflits})


@droit("gerer_expeditions", "voir_commandes")
def pdf(request, pk):
    from weasyprint import HTML

    bl = get_object_or_404(BonLivraison.objects.select_related("commande", "commande__client"), pk=pk)
    lignes = list(bl.lignes_triees())
    html = render_to_string("pdf/bon_livraison.html", {"bl": bl, "lignes": lignes, "societe": Societe.get(),
                                                       "commande": bl.commande}, request=request)
    resp = HttpResponse(HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf(), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{bl.numero}.pdf"'
    return resp


@droit("gerer_commandes", "gerer_expeditions")
@require_POST
def solder(request, commande_pk):
    commande = get_object_or_404(Commande, pk=commande_pk)
    try:
        c = services.solder_reliquats(commande, request.POST.get("motif", ""), request.user)
        messages.success(request, f"Reliquats de {c.numero} soldés : {c.get_statut_display().lower()}.")
    except ErreurMetier as e:
        messages.error(request, str(e))
    return redirect("commande", pk=commande_pk)
