"""Import du catalogue articles (CSV : ref,designation,family,page,pack_info,pack_size,verification).

Le fichier crée les articles nouveaux et met à jour les articles existants (même référence).
Les prix, la TVA, le fournisseur et le statut ne sont jamais modifiés par l'import catalogue."""
import csv
import io

from django.db import transaction

from catalogue.models import Article, Famille, ImportCatalogue

COLONNES_CATALOGUE = ["ref", "designation", "family", "page", "pack_info", "pack_size", "verification"]
CHAMPS = {"designation": "designation", "family": "famille", "page": "page", "pack_info": "pack_info",
          "pack_size": "pack_size", "verification": "verification"}


class CatalogueIllisible(Exception):
    pass


def _entier(v, defaut=None):
    v = (v or "").strip()
    if not v:
        return defaut
    try:
        return int(float(v.replace(",", ".")))
    except ValueError:
        raise ValueError(f"nombre illisible « {v} »")


def lire_catalogue(contenu: bytes):
    try:
        texte = contenu.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            texte = contenu.decode("cp1252")
        except UnicodeDecodeError:
            raise CatalogueIllisible("Encodage non reconnu (UTF-8 attendu).")
    echantillon = texte[:2000]
    sep = ";" if echantillon.count(";") > echantillon.count(",") else ","
    lecteur = csv.DictReader(io.StringIO(texte, newline=""), delimiter=sep)
    entete = [c.strip().lower() for c in (lecteur.fieldnames or [])]
    manquantes = [c for c in COLONNES_CATALOGUE if c not in entete]
    if manquantes:
        raise CatalogueIllisible(f"Colonne(s) manquante(s) : {', '.join(manquantes)}. Attendu : {','.join(COLONNES_CATALOGUE)}")
    lecteur.fieldnames = entete
    lignes, erreurs, vues = [], [], set()
    for n, row in enumerate(lecteur, start=2):
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        ref = (row.get("ref") or "").strip()
        if not ref:
            erreurs.append(f"Ligne {n} : référence vide, ligne ignorée.")
            continue
        if ref.upper() in vues:
            erreurs.append(f"Ligne {n} : référence {ref} en double, seule la première est gardée.")
            continue
        vues.add(ref.upper())
        try:
            page = _entier(row.get("page"))
            pack = _entier(row.get("pack_size"), 1) or 1
        except ValueError as e:
            erreurs.append(f"Ligne {n} ({ref}) : {e}, ligne ignorée.")
            continue
        designation = (row.get("designation") or "").strip()
        if not designation:
            erreurs.append(f"Ligne {n} ({ref}) : désignation vide, ligne ignorée.")
            continue
        lignes.append({
            "ref": ref, "designation": designation, "family": (row.get("family") or "").strip(),
            "page": page, "pack_info": (row.get("pack_info") or "").strip(), "pack_size": pack,
            "verification": (row.get("verification") or "").strip(),
        })
    return lignes, erreurs


def preparer_import(contenu, nom_fichier, utilisateur):
    """Lit le fichier et calcule l'aperçu (création / modification / inchangé) sans rien écrire au catalogue."""
    lignes, erreurs = lire_catalogue(contenu)
    existants = {a.ref.upper(): a for a in Article.objects.select_related("famille")}
    for l in lignes:
        a = existants.get(l["ref"].upper())
        if a is None:
            l["action"] = "creation"
            l["changements"] = []
            continue
        actuel = {"designation": a.designation, "family": a.famille.libelle if a.famille else "", "page": a.page,
                  "pack_info": a.pack_info, "pack_size": a.pack_size, "verification": a.verification}
        l["changements"] = [c for c in CHAMPS if actuel[c] != l[c]]
        l["action"] = "modification" if l["changements"] else "inchange"
    imp = ImportCatalogue.objects.create(
        utilisateur=utilisateur, nom_fichier=nom_fichier, lignes=lignes, erreurs=erreurs,
        nb_crees=sum(l["action"] == "creation" for l in lignes),
        nb_modifies=sum(l["action"] == "modification" for l in lignes),
        nb_inchanges=sum(l["action"] == "inchange" for l in lignes),
    )
    return imp


@transaction.atomic
def appliquer_import(imp):
    if imp.statut != "apercu":
        raise ValueError("Cet import a déjà été traité.")
    familles = {f.libelle: f for f in Famille.objects.all()}
    for l in imp.lignes:
        if l["action"] == "inchange":
            continue
        famille = None
        if l["family"]:
            famille = familles.get(l["family"])
            if famille is None:
                famille = familles[l["family"]] = Famille.objects.create(libelle=l["family"])
        a = Article.objects.filter(ref__iexact=l["ref"]).first() or Article(ref=l["ref"])
        a.designation = l["designation"]
        a.famille = famille
        a.page = l["page"]
        a.pack_info = l["pack_info"]
        a.pack_size = l["pack_size"]
        a.verification = l["verification"]
        a.save()
    imp.statut = "applique"
    imp.save(update_fields=["statut"])
    return imp
