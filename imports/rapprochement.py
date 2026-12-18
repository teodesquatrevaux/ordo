"""Rapprochement des clients (par nom) et des articles (par référence) reçus d'Ordo."""
import difflib

from catalogue.models import Article
from core.texte import normaliser_nom, normaliser_ref
from tiers.models import AliasArticleClient, Client, NomAlternatifClient

MOTS_VIDES = {"les", "des", "aux", "pour", "sur", "atelier", "ateliers", "ets", "etablissements", "societe", "groupe"}


def trouver_client(nom):
    """Client exact (nom normalisé ou nom alternatif appris) ou None."""
    n = normaliser_nom(nom)
    if not n:
        return None
    client = Client.objects.filter(nom_normalise=n, actif=True).first()
    if client:
        return client
    alt = NomAlternatifClient.objects.filter(libelle_normalise=n).select_related("client").first()
    return alt.client if alt else None


def suggestions_clients(nom, limite=3):
    n = normaliser_nom(nom)
    if not n:
        return []
    mots = {m for m in n.split() if len(m) > 2 and m not in MOTS_VIDES}
    scores = []
    for c in Client.objects.filter(actif=True).only("id", "raison_sociale", "nom_normalise", "code"):
        ratio = difflib.SequenceMatcher(None, n, c.nom_normalise).ratio()
        communs = mots & set(c.nom_normalise.split())
        score = max(ratio, 0.5 + 0.1 * len(communs) if communs else 0)
        if score >= 0.55:
            scores.append((score, c))
    scores.sort(key=lambda x: -x[0])
    return [c for _, c in scores[:limite]]


class IndexArticles:
    """Index en mémoire des articles et des alias, pour un import rapide."""

    def __init__(self):
        self.par_ref = {}
        self.par_ref_norm = {}
        for a in Article.objects.select_related("famille").all():
            self.par_ref[a.ref.upper()] = a
            self.par_ref_norm.setdefault(normaliser_ref(a.ref), a)
        self.alias = {}
        for al in AliasArticleClient.objects.select_related("article", "article__famille"):
            self.alias[(al.client_id, al.ref_client_normalisee)] = al.article

    def trouver(self, ref, client=None):
        """Référence exacte, puis alias du client. Pas de choix approximatif automatique."""
        if not ref:
            return None
        a = self.par_ref.get(ref.strip().upper())
        if a:
            return a
        if client is not None:
            return self.alias.get((client.id, normaliser_ref(ref)))
        return None


def suggestions_articles(ref, designation="", limite=5):
    """Propositions pour une référence inconnue : réf. normalisée, O/0, réf. proches, désignation."""
    articles = list(Article.objects.filter(actif=True).only("id", "ref", "designation", "pack_size", "prix_vente_ht"))
    trouves = []

    def ajouter(a):
        if a and a not in trouves:
            trouves.append(a)

    rn = normaliser_ref(ref)
    if rn:
        variantes = {rn, rn.replace("O", "0"), rn.replace("0", "O"), rn.replace("I", "1"), rn.replace("L", "1")}
        for a in articles:
            if normaliser_ref(a.ref) in variantes:
                ajouter(a)
        par_norm = {normaliser_ref(a.ref): a for a in articles}
        for proche in difflib.get_close_matches(rn, list(par_norm), n=limite, cutoff=0.7):
            ajouter(par_norm[proche])
    if designation and len(trouves) < limite:
        d = normaliser_nom(designation)
        mots = {m for m in d.split() if len(m) > 2}
        if mots:
            scores = []
            for a in articles:
                da = set(normaliser_nom(a.designation).split())
                commun = len(mots & da)
                if commun:
                    scores.append((commun / len(mots), a))
            scores.sort(key=lambda x: -x[0])
            for s, a in scores[:limite]:
                if s >= 0.4:
                    ajouter(a)
    return trouves[:limite]
