"""Lecture d'un fichier d'import Ordo.

Format : CSV séparateur « ; », UTF-8 (avec ou sans BOM), virgule ou point décimal, colonnes
numero_commande_client;client;date_commande;date_livraison;ligne;reference;designation;quantite;prix_unitaire_ht
Une ligne par article, regroupées par numero_commande_client.

Le fichier n'est rejeté que s'il est illisible (encodage, colonnes manquantes). Toute autre anomalie est
reportée sur la ligne concernée, qui sera créée « à vérifier ».
"""
import csv
import datetime
import io
from dataclasses import dataclass, field

from core.texte import lire_decimal, normaliser_nom

COLONNES = [
    "numero_commande_client", "client", "date_commande", "date_livraison", "ligne",
    "reference", "designation", "quantite", "prix_unitaire_ht",
]


class FichierIllisible(Exception):
    def __init__(self, erreurs):
        super().__init__("; ".join(erreurs))
        self.erreurs = erreurs


@dataclass
class LigneLue:
    numero_fichier: int  # n° de ligne physique dans le fichier (pour les messages)
    ligne: int | None
    reference: str
    designation: str
    quantite_brute: str
    prix_brut: str
    quantite: int | None = None
    prix: object = None
    motifs: list = field(default_factory=list)


@dataclass
class CommandeLue:
    numero_commande_client: str
    client: str
    date_commande: datetime.date | None
    date_livraison: datetime.date | None
    lignes: list = field(default_factory=list)
    avertissements: list = field(default_factory=list)

    def en_dict(self):
        return {
            "numero_commande_client": self.numero_commande_client,
            "client": self.client,
            "date_commande": self.date_commande.isoformat() if self.date_commande else None,
            "date_livraison": self.date_livraison.isoformat() if self.date_livraison else None,
            "avertissements": self.avertissements,
            "lignes": [
                {"numero_fichier": l.numero_fichier, "ligne": l.ligne, "reference": l.reference, "designation": l.designation,
                 "quantite": l.quantite_brute, "prix_unitaire_ht": l.prix_brut}
                for l in self.lignes
            ],
        }


def lire_date(texte):
    s = (texte or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"date illisible : « {s} »")


def decoder(contenu: bytes) -> str:
    if not contenu or not contenu.strip():
        raise FichierIllisible(["Le fichier est vide."])
    try:
        return contenu.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FichierIllisible(["Encodage invalide : le fichier doit être en UTF-8 (export Ordo)."])


def lire_ligne(n, row):
    l = LigneLue(
        numero_fichier=n,
        ligne=None,
        reference=(row.get("reference") or "").strip(),
        designation=(row.get("designation") or "").strip(),
        quantite_brute=(row.get("quantite") or "").strip(),
        prix_brut=(row.get("prix_unitaire_ht") or "").strip(),
    )
    try:
        l.ligne = int(lire_decimal(row.get("ligne"))) if (row.get("ligne") or "").strip() else None
    except ValueError:
        l.ligne = None
    try:
        q = lire_decimal(l.quantite_brute)
        if q is None:
            l.motifs.append("qte_vide")
        elif q != q.to_integral_value() or q < 0:
            l.motifs.append("qte_invalide")
        else:
            l.quantite = int(q)
    except ValueError:
        l.motifs.append("qte_invalide")
    try:
        p = lire_decimal(l.prix_brut)
        if p is None:
            l.motifs.append("prix_vide")
        elif p < 0:
            l.motifs.append("prix_invalide")
        else:
            l.prix = p
    except ValueError:
        l.motifs.append("prix_invalide")
    return l


def lire_fichier(contenu: bytes):
    """Renvoie (liste de CommandeLue, avertissements du fichier). Lève FichierIllisible."""
    texte = decoder(contenu)
    lecteur = csv.reader(io.StringIO(texte, newline=""), delimiter=";")
    try:
        entete = next(lecteur)
    except StopIteration:
        raise FichierIllisible(["Le fichier est vide."])
    entete = [c.strip().lower().lstrip("\ufeff") for c in entete]
    if len(entete) == 1 and ("," in entete[0] or "\t" in entete[0]):
        raise FichierIllisible(["Séparateur invalide : les colonnes doivent être séparées par « ; »."])
    manquantes = [c for c in COLONNES if c not in entete]
    if manquantes:
        raise FichierIllisible([f"Colonne(s) manquante(s) : {', '.join(manquantes)}."])
    avertissements = []
    en_trop = [c for c in entete if c and c not in COLONNES]
    if en_trop:
        avertissements.append(f"Colonne(s) ignorée(s) : {', '.join(en_trop)}.")
    idx = {c: entete.index(c) for c in COLONNES}

    commandes = {}
    ordre = []
    lignes_mal_formees = []
    besoin = max(idx.values()) + 1
    for n, cellules in enumerate(lecteur, start=2):
        if not any((c or "").strip() for c in cellules):
            continue  # ligne entièrement vide : ignorée
        # Structure de la ligne : trop peu de colonnes (mauvais séparateur) ou trop de valeurs
        # (« ; » non protégé dans une désignation) décaleraient les champs : le fichier est illisible.
        if len(cellules) < besoin or any((c or "").strip() for c in cellules[len(entete):]):
            lignes_mal_formees.append(n)
            continue
        row = {c: (cellules[i] if i < len(cellules) else "") for c, i in idx.items()}
        numero = row["numero_commande_client"].strip()
        client = row["client"].strip()
        # Sans numéro de commande client : regroupement par client et date
        cle = ("num", numero, normaliser_nom(client)) if numero else ("sans", normaliser_nom(client), row["date_commande"].strip())
        if cle not in commandes:
            cmd = CommandeLue(numero_commande_client=numero, client=client, date_commande=None, date_livraison=None)
            for champ in ("date_commande", "date_livraison"):
                try:
                    setattr(cmd, champ, lire_date(row[champ]))
                except ValueError as e:
                    cmd.avertissements.append(f"Ligne {n} : {e}.")
            if not numero:
                cmd.avertissements.append("Pas de numéro de commande client : lignes regroupées par client et date à l'intérieur de ce fichier ; "
                                            "aucun contrôle de doublon possible pour cette commande.")
            if not client:
                cmd.avertissements.append("Nom du client absent.")
            commandes[cle] = cmd
            ordre.append(cle)
        cmd = commandes[cle]
        if client and client != cmd.client:
            cmd.avertissements.append(f"Ligne {n} : client « {client} » différent de « {cmd.client} » pour la même commande.")
        cmd.lignes.append(lire_ligne(n, row))

    if lignes_mal_formees:
        exemples = ", ".join(str(n) for n in lignes_mal_formees[:5]) + ("…" if len(lignes_mal_formees) > 5 else "")
        raise FichierIllisible([f"{len(lignes_mal_formees)} ligne(s) n'ont pas les {len(entete)} colonnes de l'en-tête "
                                f"(lignes {exemples}) : séparateur « ; » attendu, ou « ; » non protégé dans un champ."])
    if not ordre:
        raise FichierIllisible(["Aucune ligne de commande dans le fichier."])
    return [commandes[c] for c in ordre], avertissements
