from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone


class CommandeFournisseur(models.Model):
    STATUTS = [
        ("brouillon", "Brouillon"),
        ("envoyee", "Envoyée"),
        ("partiellement_recue", "Partiellement reçue"),
        ("recue", "Reçue"),
        ("soldee", "Soldée (reliquat abandonné)"),
        ("annulee", "Annulée"),
    ]
    OUVERTS = ("envoyee", "partiellement_recue")

    numero = models.CharField("n° de commande fournisseur", max_length=30, unique=True, editable=False)
    fournisseur = models.ForeignKey("tiers.Fournisseur", verbose_name="fournisseur", on_delete=models.PROTECT, related_name="commandes")
    statut = models.CharField("statut", max_length=30, choices=STATUTS, default="brouillon", db_index=True)
    date_commande = models.DateField("date de commande", null=True, blank=True)
    date_prevue = models.DateField("réception prévue", null=True, blank=True)
    commentaire = models.TextField("commentaire (imprimé)", blank=True)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    envoyee_le = models.DateTimeField("envoyée le", null=True, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "commande fournisseur"
        verbose_name_plural = "commandes fournisseurs"
        ordering = ["-cree_le", "-id"]

    def __str__(self):
        return self.numero

    def save(self, *args, **kwargs):
        if not self.numero:
            from core.models import Sequence
            self.numero = Sequence.suivant("CF")
        super().save(*args, **kwargs)

    @property
    def modifiable(self):
        return self.statut == "brouillon"

    @property
    def ouverte(self):
        """Envoyée et pas entièrement reçue : réceptionnable."""
        return self.statut in self.OUVERTS

    @property
    def total_ht(self):
        return sum((l.montant_ht for l in self.lignes.all()), Decimal("0"))

    @property
    def en_retard(self):
        return self.statut in self.OUVERTS and self.date_prevue and self.date_prevue < timezone.localdate()

    def lignes_triees(self):
        return self.lignes.select_related("article", "article__stock").order_by("numero", "id")


class LigneCF(models.Model):
    cf = models.ForeignKey(CommandeFournisseur, on_delete=models.CASCADE, related_name="lignes")
    numero = models.PositiveIntegerField(default=1)
    article = models.ForeignKey("catalogue.Article", verbose_name="article", on_delete=models.PROTECT, related_name="lignes_achat")
    ref_fournisseur = models.CharField("réf. fournisseur", max_length=50, blank=True)
    designation = models.CharField("désignation", max_length=300)
    quantite = models.PositiveIntegerField("quantité commandée")
    prix_achat_ht = models.DecimalField("prix d'achat HT", max_digits=12, decimal_places=4)
    qte_recue = models.PositiveIntegerField("qté reçue", default=0)
    qte_soldee = models.PositiveIntegerField("reliquat abandonné", default=0)

    class Meta:
        verbose_name = "ligne de commande fournisseur"
        ordering = ["numero", "id"]

    def __str__(self):
        return f"{self.cf.numero} / {self.article.ref} × {self.quantite}"

    def audit_parent(self):
        return self.cf

    @property
    def reste(self):
        return max(self.quantite - self.qte_recue - self.qte_soldee, 0)

    @property
    def montant_ht(self):
        return (self.prix_achat_ht * self.quantite).quantize(Decimal("0.01"), ROUND_HALF_UP)


class Reception(models.Model):
    numero = models.CharField("n° de réception", max_length=30, unique=True, editable=False)
    cf = models.ForeignKey(CommandeFournisseur, verbose_name="commande fournisseur", on_delete=models.PROTECT, related_name="receptions")
    date = models.DateField("date de réception")
    bl_fournisseur = models.CharField("n° BL du fournisseur", max_length=100, blank=True)
    commentaire = models.CharField("commentaire", max_length=300, blank=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "réception"
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.numero

    def save(self, *args, **kwargs):
        if not self.numero:
            from core.models import Sequence
            self.numero = Sequence.suivant("RE", self.date.year if self.date else None)
        super().save(*args, **kwargs)

    def audit_parent(self):
        return self.cf


class LigneReception(models.Model):
    reception = models.ForeignKey(Reception, on_delete=models.CASCADE, related_name="lignes")
    ligne_cf = models.ForeignKey(LigneCF, on_delete=models.PROTECT, related_name="lignes_reception")
    quantite = models.PositiveIntegerField("quantité reçue")

    class Meta:
        verbose_name = "ligne de réception"
