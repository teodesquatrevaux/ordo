from django.contrib import messages
from django.contrib.auth.context_processors import PermWrapper
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from catalogue.models import Article
from core.models import JournalAudit, Societe
from core.vues import droit, paginer
from imports.rapprochement import suggestions_articles, suggestions_clients
from imports.services import choisir_client, retenir_alias
from tiers.models import Client
from ventes import services
from ventes.forms import CommandeForm, LigneForm
from ventes.models import Commande, LigneCommande


def url_suivante(request, defaut=None):
    """URL de retour transmise par un formulaire (« suivant »), si elle est sûre et désigne bien une page.
    Une ancre seule (« #commande-26 ») ou une adresse externe est refusée : on revient à la valeur par défaut."""
    s = (request.POST.get("suivant") or request.GET.get("suivant") or "").strip()
    if s and s.startswith("/") and not s.startswith("//") and url_has_allowed_host_and_scheme(s, allowed_hosts={request.get_host()}):
        return s
    return defaut


def _suivant(request, defaut):
    return url_suivante(request, defaut)


def articles_actifs():
    return Article.objects.filter(actif=True).only("ref", "designation").order_by("ref")


@droit("voir_commandes")
def liste(request):
    qs = Commande.objects.select_related("client").prefetch_related("lignes")
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(numero__icontains=f["q"]) | Q(ref_client__icontains=f["q"]) | Q(client__raison_sociale__icontains=f["q"])
                       | Q(client_nom_recu__icontains=f["q"]) | Q(lignes__article__ref__iexact=f["q"])).distinct()
    if f.get("statut"):
        qs = qs.filter(statut=f["statut"])
    if f.get("client"):
        qs = qs.filter(client_id=f["client"])
    if f.get("origine"):
        qs = qs.filter(origine=f["origine"])
    if f.get("du"):
        qs = qs.filter(date_commande__gte=f["du"])
    if f.get("au"):
        qs = qs.filter(date_commande__lte=f["au"])
    if f.get("a_verifier"):
        ids = [c.id for c in qs.filter(statut="brouillon") if c.a_verifier]
        qs = qs.filter(id__in=ids)
    return render(request, "ventes/liste.html", {
        "page": paginer(request, qs), "statuts": Commande.STATUTS, "origines": Commande.ORIGINES,
        "clients": Client.objects.filter(actif=True).only("id", "raison_sociale"),
    })


@droit("gerer_commandes")
def creer(request):
    form = CommandeForm(request.POST or None, initial={"client": request.GET.get("client")})
    if request.method == "POST" and form.is_valid():
        cmd = form.save(commit=False)
        cmd.client_nom_recu = cmd.client.raison_sociale
        cmd.adresse_livraison = cmd.client.adresse_livraison
        cmd.adresse_facturation = cmd.client.adresse_facturation
        cmd.cree_par = request.user
        cmd.origine = "manuelle"
        cmd.save()
        messages.success(request, f"Commande {cmd.numero} créée : ajoutez les lignes.")
        return redirect("commande", pk=cmd.pk)
    return render(request, "ventes/creer.html", {"form": form})


def page_courante(request):
    """Page affichée par le navigateur (pour les requêtes HTMX, celle d'où part la requête)."""
    from urllib.parse import urlparse
    hx = request.headers.get("HX-Current-URL")
    if hx:
        u = urlparse(hx)
        return u.path + (f"?{u.query}" if u.query else "")
    return request.get_full_path()


def contexte_commande(commande, request):
    return {
        "page_courante": page_courante(request),
        "commande": commande,
        "lignes": commande.lignes_triees(),
        "totaux": commande.totaux(),
        "raisons": services.raisons_blocage(commande) if commande.statut == "brouillon" else [],
        "peut_modifier": commande.modifiable and request.user.has_perm("core.gerer_commandes"),
        "peut_gerer": request.user.has_perm("core.gerer_commandes"),
        "suggestions_clients": suggestions_clients(commande.client_nom_recu) if commande.client_id is None else [],
        "request": request,
    }


def _factures_commande(commande):
    from facturation.models import Facture
    return Facture.objects.filter(lignes__ligne_commande__commande=commande).distinct().order_by("date_facture", "id")


@droit("voir_commandes")
def fiche(request, pk):
    commande = get_object_or_404(Commande.objects.select_related("client", "adresse_livraison", "adresse_facturation", "lot_import"), pk=pk)
    peut = request.user.has_perm("core.gerer_commandes")
    form = CommandeForm(request.POST or None, instance=commande) if peut else None
    if request.method == "POST" and peut and form.is_valid():
        ancien_client = Commande.objects.get(pk=pk).client_id
        cmd = form.save()
        if cmd.client_id != ancien_client:
            services.definir_client(cmd, cmd.client)
        messages.success(request, "Commande enregistrée.")
        return redirect("commande", pk=pk)
    ctx = contexte_commande(commande, request)
    ctx.update({
        "form": form, "articles": articles_actifs(), "clients": Client.objects.filter(actif=True).only("id", "raison_sociale"),
        "historique": JournalAudit.objects.filter(Q(objet_type="Commande", objet_id=str(pk)) | Q(parent_type="Commande", parent_id=str(pk)))[:60],
        "factures": _factures_commande(commande),
    })
    return render(request, "ventes/fiche.html", ctx)


# --- lignes (utilisées par la fiche commande et par l'écran de contrôle d'import) ------------------------------

def _rendu_ligne(request, ligne, edition=False, form=None, article_propose=None):
    commande = ligne.commande
    ctx = contexte_commande(commande, request)
    ctx.update({"ligne": ligne})
    if edition:
        if form is None:
            initial = {
                "article_ref": article_propose.ref if article_propose else (ligne.article.ref if ligne.article else ""),
                "designation": ligne.designation, "quantite": ligne.quantite,
                "prix_unitaire_ht": ligne.prix_unitaire_ht if ligne.origine_prix != "tarif" else None,
                "conditionnement_accepte": ligne.conditionnement_accepte, "retenir": True,
            }
            form = LigneForm(initial=initial)
        ctx.update({"form": form, "suggestions": suggestions_articles(ligne.ref_recue, (ligne.donnees_import or {}).get("designation") or ligne.designation)
                    if ligne.article_id is None else []})
        html = render_to_string("ventes/_ligne_form.html", ctx, request=request)
    else:
        html = render_to_string("ventes/_ligne.html", ctx, request=request)
        # mises à jour hors bande (totaux, état de la commande, compteurs du lot), dans un <template>
        # pour qu'htmx ne les mélange pas à la ligne de tableau
        html += "<template>" + _maj_hors_bande(request, commande, ctx) + "</template>"
    return HttpResponse(html)


def _maj_hors_bande(request, commande, ctx):
    html = render_to_string("ventes/_totaux.html", {**ctx, "oob": True}, request=request)
    html += render_to_string("ventes/_etat.html", {**ctx, "oob": True}, request=request)
    return html + _entete_lot_oob(request, commande)


def _entete_lot_oob(request, commande):
    """Sur l'écran de contrôle, rafraîchit aussi les compteurs du lot."""
    if not commande.lot_import_id or "/imports/lots/" not in page_courante(request):
        return ""
    from imports.models import LotImport
    lot = LotImport.objects.get(pk=commande.lot_import_id)
    lot.mettre_a_jour_statut()
    nb_pretes = sum(1 for c in lot.commandes.filter(statut="brouillon") if not services.raisons_blocage(c))
    return render_to_string("imports/_entete_lot.html", {"lot": lot, "nb_pretes": nb_pretes, "oob": True, "perms": PermWrapper(request.user)}, request=request)


def _ligne(pk, lpk):
    return get_object_or_404(LigneCommande.objects.select_related("commande", "commande__client", "article", "article__stock"), pk=lpk, commande_id=pk)


@droit("voir_commandes")
def ligne_vue(request, pk, lpk):
    return _rendu_ligne(request, _ligne(pk, lpk))


@droit("gerer_commandes")
def ligne_modifier(request, pk, lpk):
    ligne = _ligne(pk, lpk)
    commande = ligne.commande
    if not commande.modifiable:
        return HttpResponse("Commande non modifiable", status=409)
    if request.method == "GET":
        propose = Article.objects.filter(ref=request.GET.get("article")).first() if request.GET.get("article") else None
        return _rendu_ligne(request, ligne, edition=True, article_propose=propose)
    form = LigneForm(request.POST)
    if not form.is_valid():
        return _rendu_ligne(request, ligne, edition=True, form=form)
    d = form.cleaned_data
    article = d["article_ref"]
    article_change = article != ligne.article
    ligne.quantite = d["quantite"]
    ligne.conditionnement_accepte = d["conditionnement_accepte"]
    if d["prix_unitaire_ht"] is not None:
        if not (ligne.origine_prix == "fichier" and d["prix_unitaire_ht"] == ligne.prix_unitaire_ht):
            ligne.origine_prix = "manuel"
        ligne.prix_unitaire_ht = d["prix_unitaire_ht"]
    else:
        ligne.prix_unitaire_ht = None
        ligne.origine_prix = "tarif"
    designation_saisie = d["designation"] if d["designation"] and d["designation"] != ligne.designation else None
    services.appliquer_article(ligne, article, commande.client)
    if designation_saisie:
        ligne.designation = designation_saisie
    services.controler_ligne(ligne)  # revue par l'ADV : les motifs de lecture du fichier sont levés
    ligne.save()
    if article_change and article is not None and d["retenir"] and ligne.ref_recue:
        alias = retenir_alias(commande, ligne)
        if alias:
            messages.success(request, f"Retenu pour {commande.client} : « {alias.ref_client} » = {article.ref}.")
    if commande.lot_import_id:
        commande.lot_import.mettre_a_jour_statut()
    return _rendu_ligne(request, LigneCommande.objects.select_related("commande", "article", "article__stock").get(pk=ligne.pk))


@droit("gerer_commandes")
@require_POST
def ligne_arrondir(request, pk, lpk):
    ligne = _ligne(pk, lpk)
    prop = ligne.arrondi_conditionnement
    if ligne.commande.modifiable and prop:
        ligne.quantite = prop["quantite"]
        services.controler_ligne(ligne, [m for m in ligne.motifs if m == "prix_vide"])
        ligne.save()
        if ligne.commande.lot_import_id:
            ligne.commande.lot_import.mettre_a_jour_statut()
    return _rendu_ligne(request, LigneCommande.objects.select_related("commande", "article", "article__stock").get(pk=ligne.pk))


@droit("gerer_commandes")
@require_POST
def ligne_supprimer(request, pk, lpk):
    ligne = _ligne(pk, lpk)
    commande = ligne.commande
    if commande.modifiable:
        ligne.delete()
        services.renumeroter(commande)
        if commande.lot_import_id:
            commande.lot_import.mettre_a_jour_statut()
    if request.headers.get("HX-Request"):
        ctx = contexte_commande(commande, request)
        return HttpResponse("<template>" + _maj_hors_bande(request, commande, ctx) + "</template>")
    return redirect(_suivant(request, f"/commandes/{pk}/"))


@droit("gerer_commandes")
@require_POST
def ligne_ajouter(request, pk):
    commande = get_object_or_404(Commande, pk=pk)
    suivant = _suivant(request, f"/commandes/{pk}/")
    if not commande.modifiable:
        messages.error(request, "Commande non modifiable.")
        return redirect(suivant)
    form = LigneForm(request.POST)
    if not form.is_valid() or not form.cleaned_data["article_ref"]:
        erreurs = "; ".join(" ".join(e) for e in form.errors.values()) or "Indiquez une référence article."
        messages.error(request, f"Ligne non ajoutée : {erreurs}")
        return redirect(suivant)
    d = form.cleaned_data
    n = (commande.lignes.order_by("-numero").values_list("numero", flat=True).first() or 0) + 1
    ligne = LigneCommande(commande=commande, numero=n, quantite=d["quantite"], ref_recue=d["article_ref"].ref,
                          prix_unitaire_ht=d["prix_unitaire_ht"], origine_prix="manuel" if d["prix_unitaire_ht"] is not None else "tarif",
                          conditionnement_accepte=d["conditionnement_accepte"])
    services.appliquer_article(ligne, d["article_ref"], commande.client)
    services.controler_ligne(ligne)
    ligne.save()
    if "conditionnement" in ligne.motifs:
        p = ligne.arrondi_conditionnement
        messages.warning(request, f"{ligne.article.ref} est vendu par {p['pack']} : {ligne.quantite} n'est pas un multiple. "
                                  f"Proposition : {ligne.quantite} → {p['quantite']} pièces ({p['lots']} lot(s) de {p['pack']}).")
    return redirect(suivant)


# --- client d'une commande importée ---------------------------------------------------------------------------

@droit("gerer_commandes")
@require_POST
def commande_client(request, pk):
    commande = get_object_or_404(Commande, pk=pk)
    suivant = _suivant(request, f"/commandes/{pk}/")
    # boutons radio (suggestions) et liste déroulante portent le même nom : on prend la valeur renseignée
    choix = next((v for v in request.POST.getlist("client") if v), None)
    client = Client.objects.filter(pk=choix).first() if choix else None
    if not commande.modifiable or client is None:
        messages.error(request, "Choisissez un client.")
        return redirect(suivant)
    retenir = bool(request.POST.get("retenir_nom"))
    choisir_client(commande, client, retenir_nom=retenir)
    msg = f"Commande {commande.numero} rattachée à {client}."
    if retenir and commande.client_nom_recu and commande.client_nom_recu != client.raison_sociale:
        msg += f" Le nom « {commande.client_nom_recu} » sera reconnu aux prochains imports."
    messages.success(request, msg)
    return redirect(suivant)


# --- actions de statut ----------------------------------------------------------------------------------------

@droit("gerer_commandes")
@require_POST
def action(request, pk, action):
    commande = get_object_or_404(Commande, pk=pk)
    suivant = _suivant(request, f"/commandes/{pk}/")
    try:
        if action == "confirmer":
            manques = services.confirmer(commande)
            msg = f"Commande {commande.numero} confirmée, stock réservé."
            if manques:
                msg += " Stock insuffisant (réservé/commandé) : " + ", ".join(manques) + ". Le manque restera en reliquat."
                messages.warning(request, msg)
            else:
                messages.success(request, msg)
        elif action == "brouillon":
            services.repasser_en_brouillon(commande)
            messages.success(request, f"Commande {commande.numero} repassée en brouillon, réservations libérées.")
        elif action == "annuler":
            services.annuler(commande, request.POST.get("motif", ""))
            messages.success(request, f"Commande {commande.numero} annulée.")
        else:
            messages.error(request, "Action inconnue.")
    except services.ErreurMetier as e:
        messages.error(request, str(e))
    commande.refresh_from_db()
    if commande.lot_import_id:
        commande.lot_import.mettre_a_jour_statut()
    return redirect(suivant)


@droit("voir_commandes")
def accuse_reception(request, pk):
    from weasyprint import HTML

    commande = get_object_or_404(Commande.objects.select_related("client", "client__condition_paiement", "adresse_livraison", "adresse_facturation"), pk=pk)
    if commande.client_id is None:
        messages.error(request, "Client inconnu : impossible d'éditer l'accusé de réception.")
        return redirect("commande", pk=pk)
    html = render_to_string("pdf/accuse_reception.html", {
        "commande": commande, "lignes": commande.lignes_triees(), "totaux": commande.totaux(), "societe": Societe.get(),
        "projet": commande.statut == "brouillon",
    }, request=request)
    pdf = HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf()
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="AR_{commande.numero}.pdf"'
    return resp
