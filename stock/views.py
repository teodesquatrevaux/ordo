from django.contrib import messages
from django.db.models import F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render

from catalogue.models import Article, Famille
from core.vues import droit, paginer
from stock import services
from stock.models import MouvementStock
from stock.services import STATUTS_OUVERTS
from ventes.models import LigneCommande


@droit("voir_stock")
def etat(request):
    qs = Article.objects.select_related("famille", "stock").annotate(
        physique=F("stock__physique"), reserve=F("stock__reserve"), disponible=F("stock__physique") - F("stock__reserve"))
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(ref__icontains=f["q"]) | Q(designation__icontains=f["q"]))
    if f.get("famille"):
        qs = qs.filter(famille_id=f["famille"])
    if not f.get("inactifs"):
        qs = qs.filter(actif=True)
    alerte = f.get("alerte", "")
    if alerte == "seuil":
        qs = qs.filter(disponible__lte=F("seuil_alerte"))
    elif alerte == "rupture":
        qs = qs.filter(disponible__lte=0)
    elif alerte == "incoherent":
        qs = qs.filter(reserve__gt=F("physique"))
    tri = f.get("tri") if f.get("tri") in {"ref", "-ref", "disponible", "-disponible", "physique", "-physique"} else "ref"
    qs = qs.order_by(tri)
    valeur = sum((a.physique or 0) * (a.prix_achat_ht or 0) for a in qs)
    from achats.services import a_recevoir_par_article, manques_par_article
    page = paginer(request, qs, 100)
    recevoir, manques = a_recevoir_par_article(), manques_par_article()
    for a in page:
        a.a_recevoir = recevoir.get(a.id, 0)
        a.manque = manques.get(a.id, 0)
        a.previsionnel = (a.disponible or 0) - a.manque + a.a_recevoir
    return render(request, "stock/etat.html", {"page": page, "familles": Famille.objects.all(), "alerte": alerte, "valeur": valeur})


@droit("voir_stock")
def fiche(request, pk):
    article = get_object_or_404(Article.objects.select_related("stock", "famille", "fournisseur"), pk=pk)
    if request.method == "POST":
        if not request.user.has_perm("core.gerer_stock"):
            messages.error(request, "Votre rôle ne permet pas de mouvementer le stock.")
            return redirect("stock_article", pk=pk)
        action = request.POST.get("action")
        motif = request.POST.get("motif", "").strip()
        try:
            q = int(request.POST.get("quantite", ""))
        except ValueError:
            messages.error(request, "Quantité invalide.")
            return redirect("stock_article", pk=pk)
        try:
            if action == "entree":
                _, servis = services.entree(article, q, request.user, motif or "Entrée manuelle")
                msg = f"Entrée de {q} enregistrée."
                if servis:
                    msg += " Réservé pour : " + ", ".join(f"{l.commande.numero} ({n})" for l, n in servis) + "."
                messages.success(request, msg)
            elif action == "sortie":
                services.sortie(article, q, request.user, motif or "Sortie manuelle")
                messages.success(request, f"Sortie de {q} enregistrée.")
            elif action == "correction":
                _, servis, repris = services.correction(article, q, request.user, motif)
                msg = f"Stock corrigé à {q}."
                if servis:
                    msg += " Réservé pour : " + ", ".join(f"{l.commande.numero} ({n})" for l, n in servis) + "."
                if repris:
                    msg += " Réservations reprises (stock insuffisant) : " + ", ".join(f"{l.commande.numero} ({n})" for l, n in repris) + "."
                (messages.warning if repris else messages.success)(request, msg)
            else:
                messages.error(request, "Action inconnue.")
        except services.ErreurStock as e:
            messages.error(request, str(e))
        return redirect("stock_article", pk=pk)
    mouvements = article.mouvements.select_related("utilisateur")[:100]
    attente = (LigneCommande.objects.filter(article=article, commande__statut__in=STATUTS_OUVERTS)
               .select_related("commande", "commande__client").order_by("commande__date_livraison", "commande_id"))
    attente = [l for l in attente if l.reliquat > 0]
    from achats.models import CommandeFournisseur, LigneCF
    achats = (LigneCF.objects.filter(article=article, cf__statut__in=CommandeFournisseur.OUVERTS)
              .select_related("cf", "cf__fournisseur").order_by("cf__date_prevue"))
    achats = [l for l in achats if l.reste]
    return render(request, "stock/fiche.html", {"article": article, "mouvements": mouvements, "attente": attente,
                                                "besoin": sum(l.reliquat for l in attente), "achats": achats,
                                                "a_recevoir": sum(l.reste for l in achats)})


@droit("voir_stock")
def mouvements(request):
    qs = MouvementStock.objects.select_related("article", "utilisateur")
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(article__ref__icontains=f["q"]) | Q(document__icontains=f["q"]) | Q(motif__icontains=f["q"]))
    if f.get("type"):
        qs = qs.filter(type=f["type"])
    if f.get("du"):
        qs = qs.filter(date__date__gte=f["du"])
    if f.get("au"):
        qs = qs.filter(date__date__lte=f["au"])
    totaux = qs.aggregate(entrees=Sum("quantite", filter=Q(quantite__gt=0)), sorties=Sum("quantite", filter=Q(quantite__lt=0)))
    return render(request, "stock/mouvements.html", {"page": paginer(request, qs, 100), "types": MouvementStock.TYPES, "totaux": totaux})
