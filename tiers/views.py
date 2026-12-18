from django.contrib import messages
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from catalogue.models import Article
from core.models import JournalAudit
from core.vues import droit, paginer
from tiers.forms import (AdresseForm, AliasForm, ClientCreationForm, ClientForm, ContactForm, FournisseurForm,
                         NomAlternatifForm, RemiseForm)
from tiers.models import AdresseClient, AliasArticleClient, Client, ContactClient, Fournisseur, NomAlternatifClient, RemiseClient

ENFANTS = {
    "adresse": (AdresseClient, AdresseForm, "adresses", "Adresse"),
    "contact": (ContactClient, ContactForm, "contacts", "Contact"),
    "remise": (RemiseClient, RemiseForm, "remises", "Remise"),
    "alias": (AliasArticleClient, AliasForm, "alias", "Référence client (alias)"),
    "nom": (NomAlternatifClient, NomAlternatifForm, "noms", "Nom alternatif"),
}


@droit("voir_clients")
def liste(request):
    qs = Client.objects.select_related("condition_paiement").annotate(nb_commandes=Count("commandes")).order_by("raison_sociale")
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(raison_sociale__icontains=f["q"]) | Q(code__icontains=f["q"]) | Q(siret__icontains=f["q"])
                       | Q(noms_alternatifs__libelle__icontains=f["q"])).distinct()
    if f.get("categorie"):
        qs = qs.filter(categorie=f["categorie"])
    if f.get("statut", "actifs") == "actifs":
        qs = qs.filter(actif=True)
    return render(request, "tiers/liste.html", {"page": paginer(request, qs), "categories": Client.CATEGORIES})


def _retour_sur(request):
    from ventes.views import url_suivante
    return url_suivante(request)


@droit("gerer_clients")
def creer(request):
    initial = {"raison_sociale": request.GET.get("nom", "")}
    form = ClientCreationForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        c = form.save()
        messages.success(request, f"Client {c} créé ({c.code}).")
        rattacher = request.POST.get("rattacher_commande")
        if rattacher and request.user.has_perm("core.gerer_commandes"):
            from imports.services import choisir_client
            from ventes.models import Commande
            cmd = Commande.objects.filter(pk=rattacher, statut="brouillon").first()
            if cmd:
                choisir_client(cmd, c, retenir_nom=True)
                messages.success(request, f"Commande {cmd.numero} rattachée à {c}.")
        suivant = _retour_sur(request)
        if suivant:
            return redirect(suivant)
        return redirect("client", pk=c.pk)
    return render(request, "tiers/creer.html", {"form": form, "suivant": _retour_sur(request) or ""})


@droit("voir_clients")
def fiche(request, pk, onglet="infos"):
    c = get_object_or_404(Client.objects.select_related("condition_paiement"), pk=pk)
    peut = request.user.has_perm("core.gerer_clients")
    form = ClientForm(request.POST or None, instance=c) if peut else None
    if request.method == "POST" and peut and form.is_valid():
        form.save()
        messages.success(request, "Client enregistré.")
        return redirect("client", pk=c.pk)
    solde = None
    if request.user.has_perm("core.voir_factures"):
        from facturation.views import soldes_clients
        solde = soldes_clients(c.factures.filter(statut="emise")).get(c)
    ctx = {
        "solde": solde,
        "client": c, "form": form, "onglet": request.GET.get("onglet", onglet),
        "adresses": c.adresses.all(), "contacts": c.contacts.all(),
        "remises": c.remises.select_related("famille").order_by("famille__libelle"),
        "alias": c.alias_articles.select_related("article").order_by("ref_client"),
        "noms": c.noms_alternatifs.all(),
        "commandes": c.commandes.prefetch_related("lignes").order_by("-date_commande", "-id")[:50],
        "historique": JournalAudit.objects.filter(Q(objet_type="Client", objet_id=str(c.pk)) | Q(parent_type="Client", parent_id=str(c.pk)))[:40],
    }
    return render(request, "tiers/fiche.html", ctx)


@droit("gerer_clients")
def enfant(request, pk, type_, enfant_pk=None):
    if type_ not in ENFANTS:
        raise Http404
    modele, form_cls, onglet, titre = ENFANTS[type_]
    client = get_object_or_404(Client, pk=pk)
    obj = get_object_or_404(modele, pk=enfant_pk, client=client) if enfant_pk else None
    kwargs = {"client": client} if type_ in ("remise", "alias") else {}
    if request.method == "POST" and request.POST.get("supprimer") and obj:
        obj.delete()
        messages.success(request, f"{titre} supprimé(e).")
        return redirect(f"/clients/{client.pk}/?onglet={onglet}")
    form = form_cls(request.POST or None, instance=obj, **kwargs)
    if request.method == "POST" and form.is_valid():
        o = form.save(commit=False)
        o.client = client
        o.save()
        if type_ == "adresse" and o.par_defaut:
            client.adresses.filter(type=o.type).exclude(pk=o.pk).update(par_defaut=False)
        messages.success(request, f"{titre} enregistré(e).")
        return redirect(f"/clients/{client.pk}/?onglet={onglet}")
    ctx = {"client": client, "form": form, "objet": obj, "titre": titre, "onglet": onglet}
    if type_ == "alias":
        ctx["articles"] = Article.objects.filter(actif=True).only("ref", "designation")
    return render(request, "tiers/enfant_form.html", ctx)


@droit("voir_articles", "voir_achats")
def fournisseurs(request):
    return render(request, "tiers/fournisseurs.html", {"fournisseurs": Fournisseur.objects.annotate(nb_articles=Count("articles")).order_by("raison_sociale")})


@droit("gerer_articles", "gerer_achats")
def fournisseur_form(request, pk=None):
    obj = get_object_or_404(Fournisseur, pk=pk) if pk else None
    form = FournisseurForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Fournisseur enregistré.")
        return redirect("fournisseurs")
    return render(request, "tiers/fournisseur_form.html", {"form": form, "objet": obj})
