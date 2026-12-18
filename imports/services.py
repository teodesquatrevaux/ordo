"""Import Ordo : du fichier aux commandes brouillon, puis contrôle et validation."""
import datetime
import hashlib
import time

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from core.audit import contexte_audit, enregistrer
from core.models import Sequence
from core.texte import normaliser_nom, normaliser_ref
from imports.lecture import FichierIllisible, lire_fichier
from imports.models import LotImport
from imports.rapprochement import IndexArticles, trouver_client
from tiers.models import AliasArticleClient, NomAlternatifClient
from ventes import services as ventes
from ventes.models import Commande, LigneCommande


def chercher_doublon(cmd_lue, client):
    """Commande déjà importée avec le même n° de commande client pour le même client."""
    if not cmd_lue.numero_commande_client:
        return None
    candidates = Commande.objects.filter(ref_client__iexact=cmd_lue.numero_commande_client).exclude(statut="annulee")
    nom = normaliser_nom(cmd_lue.client)
    for c in candidates.select_related("client"):
        if client is not None and c.client_id == client.id:
            return c
        if nom and normaliser_nom(c.client_nom_recu) == nom:
            return c
    return None


def creer_commande(cmd_lue, client, lot, utilisateur, origine, index=None):
    index = index or IndexArticles()
    commande = Commande.objects.create(
        client=client,
        client_nom_recu=cmd_lue.client,
        ref_client=cmd_lue.numero_commande_client,
        date_commande=cmd_lue.date_commande or timezone.localdate(),
        date_livraison=cmd_lue.date_livraison,
        adresse_livraison=client.adresse_livraison if client else None,
        adresse_facturation=client.adresse_facturation if client else None,
        origine=origine,
        lot_import=lot,
        cree_par=utilisateur,
        commentaire="\n".join(cmd_lue.avertissements),
    )
    for i, l in enumerate(cmd_lue.lignes, 1):
        ligne = LigneCommande(
            commande=commande,
            numero=i,
            ref_recue=l.reference,
            designation=l.designation,
            quantite=l.quantite,
            prix_unitaire_ht=l.prix,
            origine_prix="fichier" if l.prix is not None else "manuel",
            donnees_import={"ligne": l.ligne, "reference": l.reference, "designation": l.designation,
                            "quantite": l.quantite_brute, "prix_unitaire_ht": l.prix_brut},
        )
        ventes.appliquer_article(ligne, index.trouver(l.reference, client), client)
        ventes.controler_ligne(ligne, motifs_import=l.motifs)
        ligne.save()
    return commande


def commande_lue_depuis_dict(d):
    """Reconstruit une commande lue à partir des données gardées dans le lot (doublons)."""
    from imports.lecture import CommandeLue, lire_ligne

    cmd = CommandeLue(
        numero_commande_client=d["numero_commande_client"],
        client=d["client"],
        date_commande=datetime.date.fromisoformat(d["date_commande"]) if d.get("date_commande") else None,
        date_livraison=datetime.date.fromisoformat(d["date_livraison"]) if d.get("date_livraison") else None,
        avertissements=list(d.get("avertissements", [])),
    )
    for l in d["lignes"]:
        cmd.lignes.append(lire_ligne(l["numero_fichier"], {
            "ligne": str(l.get("ligne") or ""), "reference": l["reference"], "designation": l["designation"],
            "quantite": l["quantite"], "prix_unitaire_ht": l["prix_unitaire_ht"],
        }))
    return cmd


def importer(contenu: bytes, nom_fichier: str, utilisateur=None, source="ecran"):
    """Importe un fichier Ordo. Ne lève jamais d'exception pour un fichier illisible :
    le lot est alors enregistré en statut « rejeté » avec ses erreurs."""
    debut = time.monotonic()
    origine = "ordo_api" if source == "api" else "ordo_ecran"
    empreinte = hashlib.sha256(contenu).hexdigest()
    with contexte_audit(utilisateur=utilisateur, origine="API Ordo" if source == "api" else "import Ordo"), transaction.atomic():
        lot = LotImport(numero=Sequence.suivant("IMP"), source=source, utilisateur=utilisateur,
                        nom_fichier=nom_fichier[:255] or "import.csv", empreinte=empreinte)
        lot.fichier.save(f"{lot.numero}.csv", ContentFile(contenu), save=False)
        precedent = LotImport.objects.filter(empreinte=empreinte).exclude(statut="rejete").order_by("date").first()
        if precedent:
            lot.avertissements.append(f"Fichier identique déjà importé le {timezone.localtime(precedent.date):%d/%m/%Y à %H:%M} (lot {precedent.numero}).")
        try:
            commandes_lues, avertissements = lire_fichier(contenu)
        except FichierIllisible as e:
            lot.statut = "rejete"
            lot.erreurs = e.erreurs
            lot.duree_ms = int((time.monotonic() - debut) * 1000)
            lot.save()
            return lot
        lot.avertissements += avertissements
        lot.save()

        index = IndexArticles()
        for cmd_lue in commandes_lues:
            client = trouver_client(cmd_lue.client)
            lot.nb_lignes += len(cmd_lue.lignes)
            existante = chercher_doublon(cmd_lue, client)
            if existante:
                lot.doublons.append({
                    "commande_existante_id": existante.id,
                    "commande_existante": existante.numero,
                    "force": False,
                    "donnees": cmd_lue.en_dict(),
                })
                continue
            creer_commande(cmd_lue, client, lot, utilisateur, origine, index)
        lot.nb_doublons = len(lot.doublons)
        lot.duree_ms = int((time.monotonic() - debut) * 1000)
        lot.save()
        lot.mettre_a_jour_statut()
    return lot


def forcer_doublon(lot, indice, utilisateur):
    with contexte_audit(utilisateur=utilisateur, origine="écran"), transaction.atomic():
        return _forcer_doublon(lot, indice, utilisateur)


def _forcer_doublon(lot, indice, utilisateur):
    lot = LotImport.objects.select_for_update().get(pk=lot.pk)
    d = lot.doublons[indice]
    if d.get("force"):
        raise ventes.ErreurMetier("Cette commande a déjà été créée.")
    cmd_lue = commande_lue_depuis_dict(d["donnees"])
    client = trouver_client(cmd_lue.client)
    commande = creer_commande(cmd_lue, client, lot, utilisateur, "ordo_api" if lot.source == "api" else "ordo_ecran")
    d["force"] = True
    d["commande_creee"] = commande.numero
    d["force_par"] = utilisateur.email
    d["force_le"] = timezone.now().isoformat()
    lot.doublons[indice] = d
    lot.save(update_fields=["doublons"])
    enregistrer(commande, "action",
                message=f"Création forcée d'un doublon (n° client {cmd_lue.numero_commande_client}, déjà importé dans {d['commande_existante']}) depuis le lot {lot.numero}")
    lot.mettre_a_jour_statut()
    return commande


@transaction.atomic
def choisir_client(commande, client, retenir_nom=False):
    """Rattache un client à une commande importée ; peut mémoriser le nom reçu comme nom alternatif."""
    ventes.definir_client(commande, client)
    lignes_rapprochees = 0
    if retenir_nom and commande.client_nom_recu:
        n = normaliser_nom(commande.client_nom_recu)
        if n and n != client.nom_normalise and not NomAlternatifClient.objects.filter(libelle_normalise=n).exists():
            NomAlternatifClient.objects.create(client=client, libelle=commande.client_nom_recu)
    # les références client déjà connues pour ce client peuvent maintenant être rapprochées
    index = IndexArticles()
    for ligne in commande.lignes.filter(article__isnull=True):
        article = index.trouver(ligne.ref_recue, client)
        if article:
            ventes.appliquer_article(ligne, article, client)
            ventes.controler_ligne(ligne, [m for m in ligne.motifs if m in ("prix_vide", "qte_invalide", "prix_invalide")])
            ligne.save()
            lignes_rapprochees += 1
    if commande.lot_import_id:
        commande.lot_import.mettre_a_jour_statut()
    return lignes_rapprochees


def retenir_alias(commande, ligne):
    """Mémorise « réf. reçue → article » pour ce client (case « retenir pour ce client »)."""
    if not (commande.client_id and ligne.article_id and ligne.ref_recue):
        return None
    if normaliser_ref(ligne.ref_recue) == normaliser_ref(ligne.article.ref):
        return None
    alias, cree = AliasArticleClient.objects.update_or_create(
        client=commande.client, ref_client_normalisee=normaliser_ref(ligne.ref_recue),
        defaults={"ref_client": ligne.ref_recue, "designation_client": (ligne.donnees_import or {}).get("designation", "")[:300],
                  "article": ligne.article},
    )
    return alias


def valider_commande(commande):
    """Validation depuis l'écran de contrôle = confirmation de la commande (réserve le stock)."""
    manques = ventes.confirmer(commande)
    if commande.lot_import_id:
        commande.lot_import.mettre_a_jour_statut()
    return manques


def resume_lot(lot):
    """Résumé JSON d'un lot (réponse de l'API)."""
    commandes = []
    for c in lot.commandes.select_related("client").prefetch_related("lignes__article"):
        lignes = list(c.lignes.all())
        commandes.append({
            "numero": c.numero,
            "numero_commande_client": c.ref_client,
            "client_recu": c.client_nom_recu,
            "client": c.client.raison_sociale if c.client else None,
            "client_reconnu": c.client_id is not None,
            "statut": c.statut,
            "nb_lignes": len(lignes),
            "nb_lignes_a_verifier": sum(1 for l in lignes if l.a_verifier),
            "total_ht": str(c.totaux()["ht"]),
            "anomalies": [
                {"ligne": l.numero, "reference": l.ref_recue, "motifs": l.motifs}
                for l in lignes if l.motifs
            ],
        })
    return {
        "lot": lot.numero,
        "id": lot.id,
        "statut": lot.statut,
        "statut_libelle": lot.get_statut_display(),
        "fichier": lot.nom_fichier,
        "date": lot.date.isoformat(),
        "duree_ms": lot.duree_ms,
        "nb_commandes": lot.nb_commandes,
        "nb_lignes": lot.nb_lignes,
        "nb_lignes_a_verifier": lot.nb_a_verifier,
        "nb_clients_inconnus": lot.nb_clients_inconnus,
        "commandes": commandes,
        "doublons": [
            {"numero_commande_client": d["donnees"]["numero_commande_client"], "client": d["donnees"]["client"],
             "commande_existante": d["commande_existante"], "creation_forcee": d.get("force", False)}
            for d in lot.doublons
        ],
        "erreurs": lot.erreurs,
        "avertissements": lot.avertissements,
    }
