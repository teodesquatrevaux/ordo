from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

DEUX = Decimal("0.01")

# Motifs qui mettent une ligne « à vérifier » (empêchent la confirmation)
MOTIFS_BLOQUANTS = {
    "ref_inconnue": "Référence inconnue",
    "article_inactif": "Article inactif",
    "qte_vide": "Quantité vide",
    "qte_invalide": "Quantité illisible ou non entière",
    "prix_vide": "Prix vide : tarif client appliqué, à confirmer",
    "prix_absent": "Prix vide et aucun tarif pour cet article",
    "prix_invalide": "Prix illisible",
    "conditionnement": "Quantité non multiple du conditionnement",
}
# Alertes informatives (n'empêchent pas la confirmation)
ALERTES = {
    "ecart_prix": "Écart avec le tarif client",
    "stock_insuffisant": "Stock disponible insuffisant",
}
LIBELLES_MOTIFS = {**MOTIFS_BLOQUANTS, **ALERTES}


class Commande(models.Model):
    STATUTS = [
        ("brouillon", "Brouillon"),
        ("confirmee", "Confirmée"),
        ("en_preparation", "En préparation"),
        ("partiellement_expediee", "Partiellement expédiée"),
        ("expediee", "Expédiée"),
        ("partiellement_facturee", "Partiellement facturée"),
        ("facturee", "Facturée"),
        ("soldee", "Soldée"),
        ("annulee", "Annulée"),
    ]
    ORIGINES = [("manuelle", "Saisie manuelle"), ("ordo_ecran", "Import Ordo (écran)"), ("ordo_api", "Import Ordo (API)")]

    numero = models.CharField("n° de commande", max_length=30, unique=True, editable=False)
    client = models.ForeignKey("tiers.Client", verbose_name="client", null=True, blank=True, on_delete=models.PROTECT, related_name="commandes")
    client_nom_recu = models.CharField("nom du client reçu", max_length=200, blank=True)
    ref_client = models.CharField("n° commande client", max_length=100, blank=True, db_index=True)
    date_commande = models.DateField("date de commande", default=timezone.localdate)
    date_livraison = models.DateField("livraison souhaitée", null=True, blank=True)
    adresse_livraison = models.ForeignKey("tiers.AdresseClient", verbose_name="adresse de livraison", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    adresse_facturation = models.ForeignKey("tiers.AdresseClient", verbose_name="adresse de facturation", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    statut = models.CharField("statut", max_length=30, choices=STATUTS, default="brouillon", db_index=True)
    origine = models.CharField("origine", max_length=20, choices=ORIGINES, default="manuelle")
    lot_import = models.ForeignKey("imports.LotImport", verbose_name="lot d'import", null=True, blank=True, on_delete=models.SET_NULL, related_name="commandes")
    commentaire = models.TextField("commentaire", blank=True)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    confirmee_le = models.DateTimeField("confirmée le", null=True, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "commande client"
        ordering = ["-date_commande", "-id"]

    def __str__(self):
        return self.numero or "Nouvelle commande"

    def save(self, *args, **kwargs):
        if not self.numero:
            from core.models import Sequence
            self.numero = Sequence.suivant("CC")
        super().save(*args, **kwargs)

    @property
    def nom_client(self):
        return self.client.raison_sociale if self.client else (self.client_nom_recu or "—")

    @property
    def modifiable(self):
        return self.statut == "brouillon"

    def lignes_triees(self):
        return self.lignes.select_related("article", "article__stock", "article__famille").order_by("numero", "id")

    @property
    def nb_a_verifier(self):
        return sum(1 for l in self.lignes.all() if l.a_verifier)

    @property
    def a_verifier(self):
        return self.statut == "brouillon" and (self.client_id is None or self.nb_a_verifier > 0)

    def totaux(self):
        ht = Decimal("0")
        tva_par_taux = {}
        for l in self.lignes.all():
            m = l.montant_ht
            ht += m
            tva_par_taux[l.taux_tva] = tva_par_taux.get(l.taux_tva, Decimal("0")) + m
        tva = sum(((base * taux / 100).quantize(DEUX, ROUND_HALF_UP) for taux, base in tva_par_taux.items()), Decimal("0"))
        details = [
            {"taux": taux, "base": base.quantize(DEUX), "tva": (base * taux / 100).quantize(DEUX, ROUND_HALF_UP)}
            for taux, base in sorted(tva_par_taux.items(), reverse=True)
        ]
        return {"ht": ht.quantize(DEUX), "tva": tva, "ttc": (ht + tva).quantize(DEUX), "details_tva": details}

    @property
    def reste_a_livrer(self):
        return sum(l.reliquat for l in self.lignes.all())

    @property
    def total_ht(self):
        return self.totaux()["ht"]


class LigneCommande(models.Model):
    ORIGINES_PRIX = [("fichier", "Prix du fichier"), ("tarif", "Tarif client"), ("manuel", "Saisi")]

    commande = models.ForeignKey(Commande, on_delete=models.CASCADE, related_name="lignes")
    numero = models.PositiveIntegerField("n° de ligne", default=1)
    article = models.ForeignKey("catalogue.Article", verbose_name="article", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_commande")
    ref_recue = models.CharField("référence reçue", max_length=100, blank=True)
    designation = models.CharField("désignation", max_length=300, blank=True)
    quantite = models.IntegerField("quantité", null=True, blank=True)
    qte_reservee = models.IntegerField("qté réservée", default=0)
    qte_livree = models.IntegerField("qté livrée", default=0)
    qte_facturee = models.IntegerField("qté facturée", default=0)
    qte_soldee = models.IntegerField("reliquat soldé", default=0, help_text="Quantité qui ne sera pas livrée (reliquat abandonné)")
    prix_unitaire_ht = models.DecimalField("PU HT", max_digits=12, decimal_places=4, null=True, blank=True)
    prix_tarif_ht = models.DecimalField("tarif client HT", max_digits=12, decimal_places=4, null=True, blank=True)
    origine_prix = models.CharField("origine du prix", max_length=10, choices=ORIGINES_PRIX, default="manuel")
    taux_tva = models.DecimalField("TVA", max_digits=5, decimal_places=2, default=Decimal("20.00"))
    conditionnement_accepte = models.BooleanField("quantité hors conditionnement acceptée", default=False)
    motifs = models.JSONField("motifs à vérifier", default=list, blank=True)
    donnees_import = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "ligne de commande"
        ordering = ["numero", "id"]

    def __str__(self):
        return f"{self.commande.numero} / ligne {self.numero} ({self.article.ref if self.article else self.ref_recue or '?'})"

    def audit_parent(self):
        return self.commande

    @property
    def a_verifier(self):
        return any(m in MOTIFS_BLOQUANTS for m in self.motifs)

    @property
    def motifs_bloquants(self):
        return [(m, MOTIFS_BLOQUANTS[m]) for m in self.motifs if m in MOTIFS_BLOQUANTS]

    @property
    def montant_ht(self):
        if self.quantite and self.prix_unitaire_ht is not None:
            return (self.prix_unitaire_ht * self.quantite).quantize(DEUX, ROUND_HALF_UP)
        return Decimal("0")

    @property
    def ecart_prix(self):
        """Vrai si le prix de la ligne s'écarte du tarif client de plus de 0,01 € par unité."""
        if self.prix_unitaire_ht is None or self.prix_tarif_ht is None:
            return False
        return abs(self.prix_unitaire_ht - self.prix_tarif_ht) > DEUX

    @property
    def stock_disponible(self):
        if not self.article_id:
            return None
        stock = getattr(self.article, "stock", None)
        if stock is None:
            return 0
        dispo = stock.disponible
        # la réservation de cette ligne est déjà comptée dans le réservé
        return dispo + self.qte_reservee

    @property
    def stock_insuffisant(self):
        dispo = self.stock_disponible
        return dispo is not None and self.quantite is not None and self.statut_commande_ouvert and self.reliquat > dispo

    @property
    def statut_commande_ouvert(self):
        return self.commande.statut in ("brouillon", "confirmee", "en_preparation", "partiellement_expediee")

    @property
    def arrondi_conditionnement(self):
        """Proposition d'arrondi au multiple supérieur : (quantité proposée, nombre de lots, taille du lot)."""
        if not self.article_id or not self.quantite or self.quantite <= 0:
            return None
        pack = self.article.pack_size or 1
        if pack <= 1 or self.quantite % pack == 0:
            return None
        lots = -(-self.quantite // pack)
        return {"quantite": lots * pack, "lots": lots, "pack": pack}

    @property
    def reliquat(self):
        """Reste à livrer : commandé − livré − soldé."""
        return max((self.quantite or 0) - self.qte_livree - self.qte_soldee, 0)

    @property
    def manque(self):
        """Partie du reste à livrer qui n'est pas couverte par une réservation de stock."""
        return max(self.reliquat - self.qte_reservee, 0)
