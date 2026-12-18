from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from catalogue.forms import ArticleForm, FamilleForm, FichierForm
from catalogue.models import Article, Famille, ImportCatalogue
from catalogue.services import COLONNES_CATALOGUE, CatalogueIllisible, appliquer_import, preparer_import
from core.models import JournalAudit
from core.vues import droit, paginer
from tiers.models import Fournisseur

TRIS = {"ref", "-ref", "designation", "-designation", "famille__libelle", "-famille__libelle", "prix_vente_ht", "-prix_vente_ht",
        "stock__physique", "-stock__physique"}


@droit("voir_articles")
def liste(request):
    qs = Article.objects.select_related("famille", "stock", "fournisseur")
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(ref__icontains=f["q"]) | Q(designation__icontains=f["q"]) | Q(ref_fournisseur__icontains=f["q"]))
    if f.get("famille"):
        qs = qs.filter(famille_id=f["famille"])
    if f.get("fournisseur"):
        qs = qs.filter(fournisseur_id=f["fournisseur"])
    statut = f.get("statut", "actifs")
    if statut == "actifs":
        qs = qs.filter(actif=True)
    elif statut == "inactifs":
        qs = qs.filter(actif=False)
    if f.get("sans_prix"):
        qs = qs.filter(prix_vente_ht__isnull=True)
    tri = f.get("tri") if f.get("tri") in TRIS else "ref"
    qs = qs.order_by(tri)
    return render(request, "catalogue/liste.html", {
        "page": paginer(request, qs), "familles": Famille.objects.all(), "fournisseurs": Fournisseur.objects.all(), "statut": statut,
    })


@droit("voir_articles")
def fiche(request, pk):
    a = get_object_or_404(Article.objects.select_related("famille", "fournisseur", "stock"), pk=pk)
    peut_modifier = request.user.has_perm("core.gerer_articles")
    form = ArticleForm(request.POST or None, instance=a) if peut_modifier else None
    if request.method == "POST" and peut_modifier and form.is_valid():
        form.save()
        messages.success(request, f"Article {a.ref} enregistré.")
        return redirect("article", pk=a.pk)
    historique = JournalAudit.objects.filter(Q(objet_type="Article", objet_id=str(a.pk)) | Q(parent_type="Article", parent_id=str(a.pk)))[:30]
    lignes = a.lignes_commande.select_related("commande", "commande__client").exclude(commande__statut="annulee").order_by("-commande__date_commande")[:15]
    return render(request, "catalogue/fiche.html", {"article": a, "form": form, "historique": historique, "lignes": lignes,
                                                    "alias": a.alias_clients.select_related("client")})


@droit("gerer_articles")
def creer(request):
    form = ArticleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        a = form.save()
        from stock.models import StockArticle
        StockArticle.objects.get_or_create(article=a)
        messages.success(request, f"Article {a.ref} créé.")
        return redirect("article", pk=a.pk)
    return render(request, "catalogue/fiche.html", {"form": form, "article": None})


@droit("importer_catalogue")
def import_catalogue(request):
    form = FichierForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        f = form.cleaned_data["fichier"]
        try:
            imp = preparer_import(f.read(), f.name, request.user)
        except CatalogueIllisible as e:
            form.add_error("fichier", str(e))
        else:
            return redirect("import_catalogue_apercu", pk=imp.pk)
    return render(request, "catalogue/import.html", {"form": form, "colonnes": ",".join(COLONNES_CATALOGUE),
                                                     "historique": ImportCatalogue.objects.select_related("utilisateur")[:10]})


@droit("importer_catalogue")
def import_catalogue_apercu(request, pk):
    imp = get_object_or_404(ImportCatalogue, pk=pk)
    if request.method == "POST" and imp.statut == "apercu":
        if request.POST.get("action") == "appliquer":
            appliquer_import(imp)
            messages.success(request, f"Catalogue mis à jour : {imp.nb_crees} article(s) créé(s), {imp.nb_modifies} modifié(s).")
            return redirect("articles")
        imp.statut = "abandonne"
        imp.save(update_fields=["statut"])
        messages.info(request, "Import abandonné, rien n'a été modifié.")
        return redirect("import_catalogue")
    filtre = request.GET.get("voir", "changements")
    lignes = imp.lignes if filtre == "tout" else [l for l in imp.lignes if l["action"] != "inchange"]
    return render(request, "catalogue/import_apercu.html", {"imp": imp, "lignes": lignes, "filtre": filtre})


@droit("voir_articles")
def familles(request, pk=None):
    obj = get_object_or_404(Famille, pk=pk) if pk else None
    peut = request.user.has_perm("core.gerer_articles")
    form = FamilleForm(request.POST or None, instance=obj) if peut else None
    if request.method == "POST" and peut and form.is_valid():
        form.save()
        messages.success(request, "Famille enregistrée.")
        return redirect("familles")
    return render(request, "catalogue/familles.html", {
        "familles": Famille.objects.annotate(nb=Count("articles")).order_by("libelle"), "form": form, "objet": obj})
