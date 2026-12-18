import time
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.parsers import BaseParser, DataAndFiles, MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from core.vues import droit, paginer
from imports import services
from imports.models import LotImport
from tiers.models import Client
from ventes.services import ErreurMetier, raisons_blocage
from ventes.views import articles_actifs, contexte_commande

DESCRIPTIONS_EXEMPLES = {
    "01_commande_propre.csv": "Commande propre : tout est reconnu",
    "02_client_inconnu.csv": "Client inconnu (nom mal orthographié)",
    "03_reference_inconnue.csv": "Références inconnues ou mal saisies",
    "04_conditionnement.csv": "Quantité non multiple du conditionnement (2 au lieu de 10)",
    "05_prix_vide.csv": "Prix vides : tarif client appliqué",
    "06_ecart_prix.csv": "Prix différent du tarif",
    "07_doublon.csv": "Doublon de la commande 01 (à importer après 01)",
    "08_deux_commandes.csv": "Deux commandes dans le même fichier",
    "09_quantite_vide.csv": "Quantité vide",
}


def exemples():
    dossier = Path(settings.ORDO_FIXTURES_DIR)
    return [{"nom": p.name, "description": DESCRIPTIONS_EXEMPLES.get(p.name, "")} for p in sorted(dossier.glob("*.csv"))]


def _exemple(nom):
    chemin = (Path(settings.ORDO_FIXTURES_DIR) / nom).resolve()
    if chemin.parent != Path(settings.ORDO_FIXTURES_DIR).resolve() or not chemin.is_file() or chemin.suffix != ".csv":
        raise Http404
    return chemin


@droit("importer_ordo")
def accueil(request):
    if request.method == "POST":
        f = request.FILES.get("fichier")
        if not f:
            messages.error(request, "Choisissez un fichier CSV.")
            return redirect("imports")
        lot = services.importer(f.read(), f.name, request.user, "ecran")
        return _apres_import(request, lot)
    return render(request, "imports/accueil.html", {"exemples": exemples(), "lots": LotImport.objects.select_related("utilisateur")[:8]})


def _apres_import(request, lot):
    if lot.statut == "rejete":
        messages.error(request, f"Fichier rejeté : {' '.join(lot.erreurs)}")
    else:
        messages.success(request, f"Lot {lot.numero} importé en {lot.duree_ms} ms : {lot.nb_commandes} commande(s), "
                                  f"{lot.nb_lignes} ligne(s), {lot.nb_a_verifier} à vérifier, {lot.nb_clients_inconnus} client(s) inconnu(s), "
                                  f"{lot.nb_doublons} doublon(s).")
    return redirect("lot", pk=lot.pk)


@droit("importer_ordo")
@require_POST
def importer_exemple(request, nom):
    chemin = _exemple(nom)
    lot = services.importer(chemin.read_bytes(), chemin.name, request.user, "ecran")
    return _apres_import(request, lot)


@droit("importer_ordo")
def telecharger_exemple(request, nom):
    return FileResponse(open(_exemple(nom), "rb"), as_attachment=True, filename=nom, content_type="text/csv")


@droit("importer_ordo", "voir_commandes")
def historique(request):
    qs = LotImport.objects.select_related("utilisateur")
    if request.GET.get("statut"):
        qs = qs.filter(statut=request.GET["statut"])
    if request.GET.get("source"):
        qs = qs.filter(source=request.GET["source"])
    return render(request, "imports/historique.html", {"page": paginer(request, qs), "statuts": LotImport.STATUTS})


@droit("importer_ordo", "voir_commandes")
def lot(request, pk):
    lot = get_object_or_404(LotImport.objects.select_related("utilisateur"), pk=pk)
    commandes = lot.commandes.select_related("client", "adresse_livraison").prefetch_related("lignes__article__stock").order_by("id")
    blocs = [contexte_commande(c, request) for c in commandes]
    pretes = [b["commande"] for b in blocs if b["commande"].statut == "brouillon" and not b["raisons"]]
    return render(request, "imports/lot.html", {
        "lot": lot, "blocs": blocs, "nb_pretes": len(pretes), "articles": articles_actifs(),
        "clients": Client.objects.filter(actif=True).only("id", "raison_sociale"),
        "peut_forcer": request.user.has_perm("core.forcer_doublon"),
    })


@droit("importer_ordo", "voir_commandes")
def fichier_lot(request, pk):
    lot = get_object_or_404(LotImport, pk=pk)
    if not lot.fichier:
        raise Http404
    return FileResponse(lot.fichier.open("rb"), as_attachment=True, filename=lot.nom_fichier)


@droit("importer_ordo")
@require_POST
def valider(request, pk):
    lot = get_object_or_404(LotImport, pk=pk)
    ids = request.POST.getlist("commande")
    commandes = lot.commandes.filter(statut="brouillon")
    if ids:
        commandes = commandes.filter(pk__in=ids)
    ok, ko, manques = [], [], []
    for c in commandes:
        if raisons_blocage(c):
            ko.append(c.numero)
            continue
        try:
            m = services.valider_commande(c)
            ok.append(c.numero)
            manques += m
        except ErreurMetier:
            ko.append(c.numero)
    if ok:
        messages.success(request, f"Commande(s) validée(s) et confirmée(s) : {', '.join(ok)}.")
    if manques:
        messages.warning(request, "Stock insuffisant (réservé/commandé) : " + ", ".join(manques) + ".")
    if ko and ids:
        messages.error(request, f"Pas encore prête(s) : {', '.join(ko)}.")
    if not ok and not ko:
        messages.info(request, "Aucune commande à valider.")
    lot.mettre_a_jour_statut()
    return redirect("lot", pk=pk)


@droit("forcer_doublon")
@require_POST
def forcer(request, pk, indice):
    lot = get_object_or_404(LotImport, pk=pk)
    if indice >= len(lot.doublons):
        raise Http404
    try:
        cmd = services.forcer_doublon(lot, indice, request.user)
        messages.warning(request, f"Commande {cmd.numero} créée malgré le doublon (action tracée dans le journal d'audit).")
    except ErreurMetier as e:
        messages.error(request, str(e))
    return redirect("lot", pk=pk)


@droit("importer_ordo", "administrer")
def api_doc(request):
    return render(request, "api_doc.html")


# --- API REST ---------------------------------------------------------------------------------------------------

class CSVBrutParser(BaseParser):
    """Accepte aussi le fichier envoyé directement dans le corps (Content-Type: text/csv)."""
    media_type = "text/csv"

    def parse(self, stream, media_type=None, parser_context=None):
        request = parser_context["request"]
        nom = request.query_params.get("nom_fichier") or "import_api.csv"
        return DataAndFiles({}, {"fichier": SimpleUploadedFile(nom, stream.read(), content_type="text/csv")})


class PeutImporter(BasePermission):
    message = "Ce compte n'a pas le droit « Import Ordo »."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.has_perm("core.importer_ordo"))


@login_not_required
@api_view(["GET", "POST"])
@permission_classes([PeutImporter])
@parser_classes([MultiPartParser, CSVBrutParser])
def api_imports(request):
    """POST : importe un fichier Ordo (multipart, champ « fichier », ou corps brut text/csv).
    GET : liste des 50 derniers lots."""
    if request.method == "GET":
        return Response([{"id": l.id, "lot": l.numero, "date": l.date.isoformat(), "fichier": l.nom_fichier, "statut": l.statut,
                          "nb_commandes": l.nb_commandes, "nb_lignes_a_verifier": l.nb_a_verifier} for l in LotImport.objects.all()[:50]])
    f = request.FILES.get("fichier") or request.FILES.get("file")
    if f is None:
        return Response({"erreurs": ["Fichier manquant : envoyez-le dans le champ multipart « fichier »."]}, status=status.HTTP_400_BAD_REQUEST)
    lot = services.importer(f.read(), f.name or "import_api.csv", request.user, "api")
    corps = services.resume_lot(lot)
    corps["url"] = request.build_absolute_uri(f"/imports/lots/{lot.pk}/")
    if lot.statut == "rejete":
        return Response(corps, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    return Response(corps, status=status.HTTP_201_CREATED)


@login_not_required
@api_view(["GET"])
@permission_classes([PeutImporter])
def api_lot(request, pk):
    lot = get_object_or_404(LotImport, pk=pk)
    corps = services.resume_lot(lot)
    corps["url"] = request.build_absolute_uri(f"/imports/lots/{lot.pk}/")
    return Response(corps)
