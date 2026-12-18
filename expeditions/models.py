from django.conf import settings
from django.db import models


class BonLivraison(models.Model):
    """Bon de livraison. En préparation, il sert de document de préparation pour le magasin (pas de bon de
    préparation distinct) ; sa validation (« expédié ») sort le stock."""

    STATUTS = [("preparation", "En préparation"), ("expedie", "Expédié"), ("annule", "Annulé")]

    numero = models.CharField("n° de BL", max_length=30, unique=True, editable=False)
    commande = models.ForeignKey("ventes.Commande", verbose_name="commande", on_delete=models.PROTECT, related_name="bons_livraison")
    statut = models.CharField("statut", max_length=20, choices=STATUTS, default="preparation", db_index=True)
    adresse_livraison = models.TextField("adresse de livraison", blank=True)
    date_expedition = models.DateField("date d'expédition", null=True, blank=True)
    transporteur = models.CharField("transporteur", max_length=100, blank=True)
    numero_suivi = models.CharField("n° de suivi", max_length=100, blank=True)
    nb_colis = models.PositiveIntegerField("nombre de colis", default=1)
    poids_kg = models.DecimalField("poids (kg)", max_digits=8, decimal_places=2, null=True, blank=True)
    commentaire = models.TextField("commentaire", blank=True)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    expedie_par = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="expédié par", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    expedie_le = models.DateTimeField("validé le", null=True, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "bon de livraison"
        verbose_name_plural = "bons de livraison"
        ordering = ["-cree_le", "-id"]

    def __str__(self):
        return self.numero or "Nouveau BL"

    def save(self, *args, **kwargs):
        if not self.numero:
            from core.models import Sequence
            self.numero = Sequence.suivant("BL")
        super().save(*args, **kwargs)

    def audit_parent(self):
        return self.commande

    def lignes_triees(self):
        return self.lignes.select_related("ligne_commande", "ligne_commande__article", "ligne_commande__article__stock").order_by("ligne_commande__numero")

    @property
    def total_quantite(self):
        return sum(l.quantite for l in self.lignes.all())


class LigneBL(models.Model):
    bl = models.ForeignKey(BonLivraison, on_delete=models.CASCADE, related_name="lignes")
    ligne_commande = models.ForeignKey("ventes.LigneCommande", on_delete=models.PROTECT, related_name="lignes_bl")
    quantite = models.PositiveIntegerField("quantité expédiée", default=0)

    class Meta:
        verbose_name = "ligne de BL"
        constraints = [models.UniqueConstraint(fields=["bl", "ligne_commande"], name="ligne_bl_unique")]

    def __str__(self):
        a = self.ligne_commande.article
        return f"{self.bl.numero} / {a.ref if a else '?'} × {self.quantite}"

    def audit_parent(self):
        return self.bl

    @property
    def livre_avant(self):
        """Quantité déjà livrée sur la ligne de commande avant ce BL."""
        lc = self.ligne_commande
        if self.bl.statut != "expedie":
            return lc.qte_livree
        precedents = (LigneBL.objects.filter(ligne_commande=lc, bl__statut="expedie", bl__expedie_le__lt=self.bl.expedie_le)
                      .aggregate(t=models.Sum("quantite"))["t"])
        return precedents or 0

    @property
    def reliquat_apres(self):
        """Reste à livrer après ce BL (au moment de ce BL pour un BL déjà expédié)."""
        lc = self.ligne_commande
        solde = lc.qte_soldee if self.bl.statut == "preparation" else 0
        return max((lc.quantite or 0) - self.livre_avant - self.quantite - solde, 0)
