from django.conf import settings
from django.db import models


class StockArticle(models.Model):
    """Quantités en stock d'un article (dépôt unique). Disponible = physique − réservé."""

    article = models.OneToOneField("catalogue.Article", on_delete=models.CASCADE, related_name="stock")
    physique = models.IntegerField("stock physique", default=0)
    reserve = models.IntegerField("réservé", default=0)

    class Meta:
        verbose_name = "stock article"

    def __str__(self):
        return f"Stock {self.article.ref}"

    @property
    def disponible(self):
        return self.physique - self.reserve

    def audit_parent(self):
        return self.article


class MouvementStock(models.Model):
    TYPES = [
        ("entree", "Entrée manuelle"),
        ("sortie", "Sortie manuelle"),
        ("correction", "Correction de stock"),
        ("reception", "Réception fournisseur"),
        ("expedition", "Expédition client"),
        ("retour", "Retour client"),
        ("reservation", "Réservation (réallocation)"),
        ("liberation", "Réservation reprise"),
    ]
    date = models.DateTimeField(auto_now_add=True, db_index=True)
    article = models.ForeignKey("catalogue.Article", on_delete=models.PROTECT, related_name="mouvements")
    type = models.CharField("type", max_length=20, choices=TYPES)
    quantite = models.IntegerField("quantité (signée)")
    stock_apres = models.IntegerField("stock après")
    variation_reserve = models.IntegerField("variation du réservé", default=0)
    document = models.CharField("document", max_length=50, blank=True)
    motif = models.CharField("motif", max_length=200, blank=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "mouvement de stock"
        ordering = ["-date", "-id"]
