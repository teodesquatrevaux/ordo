import datetime

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone

from achats import services
from achats.models import CommandeFournisseur, Reception
from catalogue.models import Article
from core.models import JournalAudit, Societe
from core.texte import lire_decimal
from core.vues import droit, paginer
from tiers.forms import ArticleRefField
from tiers.models import Fournisseur
from ventes.services import ErreurMetier


@droit("voir_achats")
def liste(request):
    qs = CommandeFournisseur.objects.select_related("fournisseur").prefetch_related("lignes")
    f = request.GET
    if f.get("statut"):
        qs = qs.filter(statut=f["statut"])
    if f.get("fournisseur"):
        qs = qs.filter(fournisseur_id=f["fournisseur"])
    if f.get("retard"):
        qs = qs.filter(statut__in=CommandeFournisseur.OUVERTS, date_prevue__lt=timezone.localdate())
    if f.get("q"):
        qs = qs.filter(numero__icontains=f["q"])
    return render(request, "achats/liste.html", {"page": paginer(request, qs), "statuts": CommandeFournisseur.STATUTS,
                                                "fournisseurs": Fournisseur.objects.filter(actif=True)})


@droit("gerer_achats")
def creer(request):
    if request.method == "POST":
        fournisseur = get_object_or_404(Fournisseur, pk=request.POST.get("fournisseur"))
        cf = services.creer_cf(fournisseur, request.user)
        messages.success(request, f"{cf.numero} créée en brouillon : ajoutez les articles puis envoyez-la.")
        return redirect("cf", pk=cf.pk)
    return render(request, "achats/creer.html", {"fournisseurs": Fournisseur.objects.filter(actif=True)})


@droit("voir_achats")
def fiche(request, pk):
    cf = get_object_or_404(CommandeFournisseur.objects.select_related("fournisseur", "cree_par"), pk=pk)
    peut = request.user.has_perm("core.gerer_achats")
    if request.method == "POST":
        if not peut:
            messages.error(request, "Votre rôle ne permet pas de modifier les achats.")
            return redirect("cf", pk=pk)
        action = request.POST.get("action")
        try:
            if action == "ajouter":
                article = ArticleRefField().clean(request.POST.get("article_ref", ""))
                if article is None:
                    raise ErreurMetier("Indiquez une référence article.")
                prix = lire_decimal(request.POST.get("prix"))
                services.ajouter_ligne(cf, article, int(request.POST.get("quantite") or 0), prix)
                messages.success(request, f"{article.ref} ajouté.")
            elif action == "supprimer_ligne":
                if not cf.modifiable:
                    raise ErreurMetier("Commande envoyée : non modifiable.")
                cf.lignes.filter(pk=request.POST.get("ligne")).delete()
            elif action == "envoyer":
                d = request.POST.get("date_prevue")
                if d:
                    cf.date_prevue = datetime.date.fromisoformat(d)
                cf.commentaire = request.POST.get("commentaire", cf.commentaire)
                cf.save()
                services.envoyer(cf)
                messages.success(request, f"{cf.numero} envoyée : les quantités comptent désormais dans le stock à recevoir.")
            elif action == "recevoir":
                quantites = {int(k[2:]): int(v or 0) for k, v in request.POST.items() if k.startswith("r-")}
                d = request.POST.get("date")
                rec, servis = services.recevoir(cf, quantites, request.user, datetime.date.fromisoformat(d) if d else None,
                                                request.POST.get("bl_fournisseur", ""), request.POST.get("commentaire_reception", ""))
                msg = f"Réception {rec.numero} enregistrée : stock entré."
                if servis:
                    msg += " Réservé pour les commandes clients en attente : " + ", ".join(f"{l.commande.numero} ({q} × {l.article.ref})" for l, q in servis) + "."
                messages.success(request, msg)
            elif action == "solder":
                services.solder(cf, request.POST.get("motif", ""), request.user)
                messages.success(request, "Reliquat abandonné : la commande est soldée.")
            elif action == "annuler":
                services.annuler(cf, request.POST.get("motif", ""))
                messages.success(request, f"{cf.numero} annulée.")
            else:
                messages.error(request, "Action inconnue.")
        except (ErreurMetier, ValueError) as e:
            messages.error(request, str(e) if str(e) else "Saisie invalide.")
        except Exception as e:  # erreur de saisie de la référence (ValidationError)
            if e.__class__.__name__ == "ValidationError":
                messages.error(request, " ".join(e.messages))
            else:
                raise
        return redirect("cf", pk=pk)
    return render(request, "achats/fiche.html", {
        "cf": cf, "lignes": cf.lignes_triees(), "peut": peut, "aujourd_hui": timezone.localdate(),
        "receptions": cf.receptions.prefetch_related("lignes__ligne_cf__article"),
        "articles": Article.objects.filter(actif=True).only("ref", "designation").order_by("ref") if cf.modifiable else None,
        "historique": JournalAudit.objects.filter(parent_type="CommandeFournisseur", parent_id=str(pk)) | JournalAudit.objects.filter(objet_type="CommandeFournisseur", objet_id=str(pk)),
    })


@droit("voir_achats")
def pdf(request, pk):
    from weasyprint import HTML
    cf = get_object_or_404(CommandeFournisseur.objects.select_related("fournisseur"), pk=pk)
    html = render_to_string("pdf/commande_fournisseur.html", {"cf": cf, "lignes": cf.lignes_triees(), "societe": Societe.get()}, request=request)
    resp = HttpResponse(HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf(), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{cf.numero}.pdf"'
    return resp


@droit("voir_achats")
def propositions(request):
    if request.method == "POST":
        if not request.user.has_perm("core.gerer_achats"):
            messages.error(request, "Votre rôle ne permet pas de créer des commandes fournisseurs.")
            return redirect("propositions")
        fournisseur = get_object_or_404(Fournisseur, pk=request.POST.get("fournisseur"))
        quantites = {}
        for k, v in request.POST.items():
            if k.startswith("q-") and request.POST.get(f"c-{k[2:]}"):
                quantites[int(k[2:])] = int(v or 0)
        try:
            cf = services.creer_depuis_propositions(fournisseur, quantites, request.user)
            messages.success(request, f"{cf.numero} créée en brouillon pour {fournisseur} : vérifiez puis envoyez-la.")
            return redirect("cf", pk=cf.pk)
        except ErreurMetier as e:
            messages.error(request, str(e))
    groupes = sorted(services.propositions().items(), key=lambda x: x[0].raison_sociale if x[0] else "")
    return render(request, "achats/propositions.html", {"groupes": groupes})


@droit("voir_achats")
def receptions(request):
    qs = Reception.objects.select_related("cf", "cf__fournisseur", "utilisateur").prefetch_related("lignes")
    return render(request, "achats/receptions.html", {"page": paginer(request, qs)})
