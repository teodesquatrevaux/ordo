import calendar
import datetime
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

ZERO = Decimal("0")


def date_echeance(date_facture, jours, fin_de_mois):
    """« 30 jours date de facture » = date + 30 j ; « 45 jours fin de mois » = date + 45 j, reporté à la fin de ce mois."""
    d = date_facture + datetime.timedelta(days=jours)
    if fin_de_mois:
        d = d.replace(day=calendar.monthrange(d.year, d.month)[1])
    return d


class Facture(models.Model):
    TYPES = [("facture", "Facture"), ("avoir", "Avoir")]
    STATUTS = [("brouillon", "Brouillon"), ("emise", "Émise"), ("reglee", "Réglée")]

    type = models.CharField("type", max_length=10, choices=TYPES, default="facture")
    numero = models.CharField("numéro", max_length=30, unique=True, null=True, blank=True, editable=False)
    statut = models.CharField("statut", max_length=20, choices=STATUTS, default="brouillon", db_index=True)
    client = models.ForeignKey("tiers.Client", verbose_name="client", on_delete=models.PROTECT, related_name="factures")
    facture_origine = models.ForeignKey("self", verbose_name="facture d'origine", null=True, blank=True, on_delete=models.PROTECT, related_name="avoirs")
    date_facture = models.DateField("date", null=True, blank=True, db_index=True)
    date_echeance = models.DateField("échéance", null=True, blank=True, db_index=True)
    condition_paiement = models.CharField("conditions de paiement", max_length=100, blank=True)
    # Informations figées à la validation
    client_code = models.CharField(max_length=20, blank=True)
    client_raison_sociale = models.CharField(max_length=200, blank=True)
    client_adresse = models.TextField(blank=True)
    client_siren = models.CharField(max_length=9, blank=True)
    client_tva_intra = models.CharField(max_length=20, blank=True)
    adresse_livraison = models.TextField("adresse de livraison", blank=True)
    references = models.TextField("références (commandes, BL)", blank=True)
    motif = models.CharField("motif de l'avoir", max_length=300, blank=True)
    remise_en_stock = models.BooleanField("remettre en stock les quantités", default=False)
    commentaire = models.TextField("commentaire (imprimé)", blank=True)
    total_ht = models.DecimalField("total HT", max_digits=12, decimal_places=2, default=ZERO)
    total_tva = models.DecimalField("total TVA", max_digits=12, decimal_places=2, default=ZERO)
    total_ttc = models.DecimalField("total TTC", max_digits=12, decimal_places=2, default=ZERO)
    details_tva = models.JSONField(default=list, blank=True)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="validée par", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    validee_le = models.DateTimeField("validée le", null=True, blank=True)
    exportee_le = models.DateTimeField("exportée en comptabilité le", null=True, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "facture"
        ordering = ["-date_facture", "-numero", "-id"]

    def __str__(self):
        return self.numero or f"{self.get_type_display()} brouillon n° {self.pk}"

    @property
    def est_avoir(self):
        return self.type == "avoir"

    @property
    def signe(self):
        return -1 if self.est_avoir else 1

    @property
    def modifiable(self):
        return self.statut == "brouillon"

    @property
    def nom_client(self):
        return self.client_raison_sociale or self.client.raison_sociale

    @property
    def reglement_ou_none(self):
        return getattr(self, "reglement", None)

    @property
    def jours_retard(self):
        if self.statut != "emise" or not self.date_echeance:
            return 0
        return max((timezone.localdate() - self.date_echeance).days, 0)

    @property
    def en_retard(self):
        return self.jours_retard > 0

    @property
    def total_avoirs_ttc(self):
        return sum((a.total_ttc for a in self.avoirs.exclude(statut="brouillon")), ZERO)

    def lignes_triees(self):
        return self.lignes.order_by("ordre", "id")


class LigneFacture(models.Model):
    facture = models.ForeignKey(Facture, on_delete=models.CASCADE, related_name="lignes")
    ordre = models.PositiveIntegerField(default=1)
    ligne_bl = models.ForeignKey("expeditions.LigneBL", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_facture")
    ligne_commande = models.ForeignKey("ventes.LigneCommande", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_facture")
    ligne_origine = models.ForeignKey("self", verbose_name="ligne de la facture d'origine", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_avoir")
    article = models.ForeignKey("catalogue.Article", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    ref = models.CharField("référence", max_length=50, blank=True)
    designation = models.CharField("désignation", max_length=300)
    quantite = models.IntegerField("quantité")
    prix_unitaire_ht = models.DecimalField("PU HT", max_digits=12, decimal_places=4)
    taux_tva = models.DecimalField("TVA", max_digits=5, decimal_places=2)
    montant_ht = models.DecimalField("montant HT", max_digits=12, decimal_places=2)
    bl_numero = models.CharField("BL", max_length=30, blank=True)

    class Meta:
        verbose_name = "ligne de facture"
        ordering = ["ordre", "id"]

    def __str__(self):
        return f"{self.facture} / {self.ref or self.designation[:30]} × {self.quantite}"

    @property
    def quantite_deja_creditee(self):
        return sum(l.quantite for l in self.lignes_avoir.all())

    @property
    def quantite_creditable(self):
        return self.quantite - self.quantite_deja_creditee


class Reglement(models.Model):
    """Règlement d'une facture (ou remboursement d'un avoir). Un règlement = une facture, pour son montant total."""

    MODES = [("virement", "Virement"), ("cheque", "Chèque"), ("lcr", "LCR / effet"), ("cb", "Carte bancaire"),
             ("especes", "Espèces"), ("compensation", "Compensation (avoir)")]
    facture = models.OneToOneField(Facture, on_delete=models.CASCADE, related_name="reglement")
    date = models.DateField("date")
    montant = models.DecimalField("montant", max_digits=12, decimal_places=2)
    mode = models.CharField("mode", max_length=20, choices=MODES, default="virement")
    reference = models.CharField("référence (n° chèque, virement…)", max_length=100, blank=True)
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    saisi_le = models.DateTimeField(auto_now_add=True)
    exporte_le = models.DateTimeField("exporté en comptabilité le", null=True, blank=True)

    class Meta:
        verbose_name = "règlement"
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"Règlement {self.facture} ({self.montant} €)"

    def audit_parent(self):
        return self.facture


class ExportComptable(models.Model):
    JOURNAUX = [("ventes", "Journal des ventes (factures et avoirs)"), ("reglements", "Journal de banque (règlements)")]
    date = models.DateTimeField(auto_now_add=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    journal = models.CharField(max_length=20, choices=JOURNAUX)
    du = models.DateField()
    au = models.DateField()
    nb_pieces = models.PositiveIntegerField(default=0)
    total_debit = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    fichier = models.FileField(upload_to="exports/%Y/")

    class Meta:
        ordering = ["-date"]
