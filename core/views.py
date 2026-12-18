import datetime

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.models import Group
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework.authtoken.models import Token

from catalogue.models import Article
from core.forms import ConditionPaiementForm, ConnexionForm, SocieteForm, UtilisateurForm
from core.models import ConditionPaiement, JournalAudit, Societe, Utilisateur
from core.roles import permissions_droits
from core.vues import droit, paginer
from imports.models import LotImport
from ventes.models import Commande


class Connexion(auth_views.LoginView):
    template_name = "connexion.html"
    authentication_form = ConnexionForm
    redirect_authenticated_user = True


connexion = login_not_required(Connexion.as_view())


def tableau_de_bord(request):
    u = request.user
    aujourd_hui = timezone.localdate()
    debut_mois = aujourd_hui.replace(day=1)
    ctx = {"aujourd_hui": aujourd_hui}
    if u.has_perm("core.voir_commandes"):
        actives = Commande.objects.exclude(statut="annulee")
        du_jour = actives.filter(Q(date_commande=aujourd_hui) | Q(cree_le__date=aujourd_hui, lot_import__isnull=False)).select_related("client").prefetch_related("lignes")
        brouillons = Commande.objects.filter(statut="brouillon").select_related("client").prefetch_related("lignes")
        a_verifier = [c for c in brouillons if c.a_verifier]
        confirmees_mois = actives.filter(confirmee_le__date__gte=debut_mois).prefetch_related("lignes")
        from stock.services import STATUTS_OUVERTS as _ouverts
        en_retard = [c for c in Commande.objects.filter(statut__in=_ouverts, date_livraison__lt=aujourd_hui)
                     .select_related("client").prefetch_related("lignes").order_by("date_livraison")
                     if any(l.reliquat for l in c.lignes.all())]
        ctx.update(
            commandes_en_retard=en_retard,
            commandes_du_jour=du_jour,
            commandes_a_verifier=a_verifier,
            montant_confirme_mois=sum((c.totaux()["ht"] for c in confirmees_mois), 0),
            nb_confirmees_mois=confirmees_mois.count(),
            derniers_lots=LotImport.objects.all()[:5],
            nb_brouillons=brouillons.count(),
        )
    if u.has_perm("core.gerer_expeditions") or u.has_perm("core.voir_stock"):
        from expeditions.models import BonLivraison
        from stock.services import STATUTS_OUVERTS
        ouvertes = Commande.objects.filter(statut__in=STATUTS_OUVERTS).prefetch_related("lignes")
        pretes, retards = 0, 0
        for c in ouvertes:
            lignes = list(c.lignes.all())
            if c.statut != "en_preparation" and any(min(l.reliquat, l.qte_reservee) > 0 for l in lignes):
                pretes += 1
            if c.date_livraison and c.date_livraison < aujourd_hui and any(l.reliquat for l in lignes):
                retards += 1
        ctx.update(logistique=True, nb_a_expedier=pretes, nb_retards=retards,
                   bl_en_preparation=BonLivraison.objects.filter(statut="preparation").select_related("commande", "commande__client"),
                   expedies_jour=BonLivraison.objects.filter(statut="expedie", date_expedition=aujourd_hui).count())
    if u.has_perm("core.voir_factures"):
        from django.db.models import Sum
        from facturation.models import Facture
        from facturation.services import bl_a_facturer
        validees = Facture.objects.exclude(statut="brouillon").filter(date_facture__gte=debut_mois, date_facture__lte=aujourd_hui)
        ca = (validees.filter(type="facture").aggregate(t=Sum("total_ht"))["t"] or 0) - (validees.filter(type="avoir").aggregate(t=Sum("total_ht"))["t"] or 0)
        retard = Facture.objects.filter(type="facture", statut="emise", date_echeance__lt=aujourd_hui).select_related("client").order_by("date_echeance")
        ctx.update(facturation=True, ca_mois=ca, factures_en_retard=retard, montant_retard=sum(f.reste_a_payer for f in retard),
                   nb_bl_a_facturer=sum(len(v) for v in bl_a_facturer().values()))
    if u.has_perm("core.voir_factures"):
        import datetime as _dt
        from facturation.models import Facture
        fin_prec = debut_mois - _dt.timedelta(days=1)
        debut_prec = fin_prec.replace(day=1)
        def ca(du, au):
            qs = Facture.objects.exclude(statut="brouillon").filter(date_facture__range=(du, au))
            return sum(f.signe * f.total_ht for f in qs)
        ctx["ca_mois_precedent"] = ca(debut_prec, fin_prec)
        # CA facturé HT par semaine sur 8 semaines
        lundi = aujourd_hui - _dt.timedelta(days=aujourd_hui.weekday())
        semaines = []
        for i in range(7, -1, -1):
            d = lundi - _dt.timedelta(weeks=i)
            semaines.append({"debut": d, "ca": ca(d, d + _dt.timedelta(days=6))})
        maxi = max([s["ca"] for s in semaines] + [1])
        for s in semaines:
            s["pct"] = int(s["ca"] / maxi * 100) if s["ca"] > 0 else 0
        ctx["ca_semaines"] = semaines
    if u.has_perm("core.voir_achats"):
        import datetime as _dt
        from achats.models import CommandeFournisseur
        from achats.services import propositions
        ouvertes = CommandeFournisseur.objects.filter(statut__in=CommandeFournisseur.OUVERTS).select_related("fournisseur").order_by("date_prevue")
        ctx.update(achats=True, cf_en_retard=[c for c in ouvertes if c.en_retard],
                   receptions_attendues=[c for c in ouvertes if c.date_prevue and aujourd_hui <= c.date_prevue <= aujourd_hui + _dt.timedelta(days=7)],
                   nb_propositions=sum(len(v) for v in propositions().values()))
    if u.has_perm("core.voir_stock") or u.has_perm("core.voir_articles"):
        alertes = (Article.objects.filter(actif=True).select_related("stock")
                   .filter(stock__physique__lte=F("stock__reserve") + F("seuil_alerte")).order_by("ref"))
        ctx["alertes_stock"] = alertes
        ctx["nb_ruptures"] = sum(1 for a in alertes if a.stock.physique - a.stock.reserve <= 0)
    return render(request, "tableau_de_bord.html", ctx)


# --- Administration -------------------------------------------------------------------------------------------

@droit("administrer")
def utilisateurs(request):
    return render(request, "administration/utilisateurs.html", {"utilisateurs": Utilisateur.objects.prefetch_related("groups")})


@droit("administrer")
def utilisateur_form(request, pk=None):
    u = get_object_or_404(Utilisateur, pk=pk) if pk else None
    form = UtilisateurForm(request.POST or None, instance=u)
    if request.method == "POST" and form.is_valid():
        if u and u == request.user and not form.cleaned_data["is_active"]:
            form.add_error("is_active", "Vous ne pouvez pas désactiver votre propre compte.")
        else:
            form.save()
            messages.success(request, "Utilisateur enregistré.")
            return redirect("utilisateurs")
    return render(request, "administration/utilisateur_form.html", {"form": form, "objet": u})


@droit("administrer")
def droits(request):
    groupes = list(Group.objects.order_by("id").prefetch_related("permissions"))
    perms = list(permissions_droits().order_by("id"))
    if request.method == "POST":
        for g in groupes:
            if g.name == "Administrateur":
                continue  # l'administrateur garde tous les droits
            g.permissions.set([p for p in perms if request.POST.get(f"{g.id}-{p.id}")])
        messages.success(request, "Droits enregistrés.")
        return redirect("droits")
    matrice = [(p, [(g, p in g.permissions.all()) for g in groupes]) for p in perms]
    return render(request, "administration/droits.html", {"groupes": groupes, "matrice": matrice})


@droit("administrer")
def societe(request):
    s = Societe.get()
    form = SocieteForm(request.POST or None, request.FILES or None, instance=s)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Paramètres de la société enregistrés.")
        return redirect("societe")
    return render(request, "administration/societe.html", {"form": form})


@droit("administrer")
def conditions(request, pk=None):
    obj = get_object_or_404(ConditionPaiement, pk=pk) if pk else None
    form = ConditionPaiementForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        c = form.save()
        if c.par_defaut:
            ConditionPaiement.objects.exclude(pk=c.pk).update(par_defaut=False)
        messages.success(request, "Condition de paiement enregistrée.")
        return redirect("conditions")
    return render(request, "administration/conditions.html", {"form": form, "objet": obj, "conditions": ConditionPaiement.objects.all()})


@droit("administrer")
def jetons_api(request):
    if request.method == "POST":
        u = get_object_or_404(Utilisateur, pk=request.POST.get("utilisateur"))
        Token.objects.filter(user=u).delete()
        if request.POST.get("action") == "creer":
            t = Token.objects.create(user=u)
            messages.success(request, f"Nouveau jeton pour {u.email} : {t.key} (copiez-le maintenant).")
        else:
            messages.success(request, f"Jeton de {u.email} révoqué.")
        return redirect("jetons_api")
    return render(request, "administration/jetons.html", {
        "jetons": Token.objects.select_related("user"),
        "utilisateurs": Utilisateur.objects.filter(is_active=True, groups__permissions__codename="importer_ordo").distinct(),
    })


@droit("voir_audit", "administrer")
def journal(request):
    qs = JournalAudit.objects.select_related("utilisateur")
    f = request.GET
    if f.get("type"):
        qs = qs.filter(Q(objet_type=f["type"]) | Q(parent_type=f["type"]))
    if f.get("objet"):
        qs = qs.filter(Q(objet_id=f["objet"], objet_type=f.get("type", "")) | Q(parent_id=f["objet"], parent_type=f.get("type", "")))
    if f.get("utilisateur"):
        qs = qs.filter(utilisateur_id=f["utilisateur"])
    if f.get("q"):
        qs = qs.filter(Q(objet_libelle__icontains=f["q"]) | Q(message__icontains=f["q"]))
    if f.get("du"):
        qs = qs.filter(date__date__gte=f["du"])
    if f.get("au"):
        qs = qs.filter(date__date__lte=f["au"])
    types = JournalAudit.objects.order_by().values_list("objet_type", flat=True).distinct()
    return render(request, "administration/journal.html", {
        "page": paginer(request, qs, 100), "types": sorted(types), "utilisateurs": Utilisateur.objects.all(),
    })
