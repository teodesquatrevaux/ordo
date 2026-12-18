from decimal import Decimal

from django.conf import settings
from django.db import models

TAUX_TVA = [(Decimal("20.00"), "20 %"), (Decimal("10.00"), "10 %"), (Decimal("5.50"), "5,5 %"), (Decimal("0.00"), "0 %")]


class Famille(models.Model):
    libelle = models.CharField("libellé", max_length=150, unique=True)

    class Meta:
        verbose_name = "famille"
        ordering = ["libelle"]

    def __str__(self):
        return self.libelle


class Article(models.Model):
    ref = models.CharField("référence", max_length=50, unique=True)
    designation = models.CharField("désignation", max_length=300)
    famille = models.ForeignKey(Famille, verbose_name="famille", null=True, blank=True, on_delete=models.SET_NULL, related_name="articles")
    page = models.PositiveIntegerField("page catalogue", null=True, blank=True)
    unite_vente = models.CharField("unité de vente", max_length=20, default="pièce")
    pack_info = models.CharField("conditionnement (texte)", max_length=200, blank=True)
    pack_size = models.PositiveIntegerField("vendu par", default=1, help_text="Quantité minimale et multiple de vente")
    prix_achat_ht = models.DecimalField("prix d'achat HT", max_digits=12, decimal_places=2, null=True, blank=True)
    prix_vente_ht = models.DecimalField("prix de vente HT", max_digits=12, decimal_places=2, null=True, blank=True)
    taux_tva = models.DecimalField("TVA", max_digits=5, decimal_places=2, choices=TAUX_TVA, default=Decimal("20.00"))
    fournisseur = models.ForeignKey("tiers.Fournisseur", verbose_name="fournisseur", null=True, blank=True, on_delete=models.SET_NULL, related_name="articles")
    ref_fournisseur = models.CharField("réf. fournisseur", max_length=50, blank=True)
    seuil_alerte = models.PositiveIntegerField("seuil d'alerte stock", default=0)
    verification = models.CharField("vérification", max_length=50, blank=True)
    actif = models.BooleanField("actif", default=True)
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "article"
        ordering = ["ref"]

    def __str__(self):
        return f"{self.ref} — {self.designation[:60]}"

    @property
    def marge_pct(self):
        if self.prix_achat_ht and self.prix_vente_ht:
            return ((self.prix_vente_ht - self.prix_achat_ht) / self.prix_vente_ht * 100).quantize(Decimal("0.1"))
        return None


class ImportCatalogue(models.Model):
    STATUTS = [("apercu", "Aperçu"), ("applique", "Appliqué"), ("abandonne", "Abandonné")]
    date = models.DateTimeField(auto_now_add=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    nom_fichier = models.CharField(max_length=255)
    statut = models.CharField(max_length=20, choices=STATUTS, default="apercu")
    lignes = models.JSONField(default=list)
    erreurs = models.JSONField(default=list)
    nb_crees = models.PositiveIntegerField(default=0)
    nb_modifies = models.PositiveIntegerField(default=0)
    nb_inchanges = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-date"]
