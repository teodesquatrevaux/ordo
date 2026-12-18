from decimal import Decimal

from django.db import models

from core.texte import normaliser_nom, normaliser_ref


class Fournisseur(models.Model):
    code = models.CharField("code", max_length=20, unique=True)
    raison_sociale = models.CharField("raison sociale", max_length=200)
    siret = models.CharField("SIRET", max_length=14, blank=True)
    contact = models.CharField("contact", max_length=150, blank=True)
    email = models.EmailField("email", blank=True)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    adresse = models.CharField("adresse", max_length=250, blank=True)
    delai_jours = models.PositiveIntegerField("délai de livraison (jours)", default=7)
    conditions = models.CharField("conditions d'achat", max_length=200, blank=True)
    actif = models.BooleanField("actif", default=True)

    class Meta:
        verbose_name = "fournisseur"
        ordering = ["raison_sociale"]

    def __str__(self):
        return self.raison_sociale


class Client(models.Model):
    CATEGORIES = [("industriel", "Industriel"), ("atelier", "Atelier"), ("revendeur", "Revendeur"), ("autre", "Autre")]
    code = models.CharField("code", max_length=20, unique=True)
    raison_sociale = models.CharField("raison sociale", max_length=200)
    nom_normalise = models.CharField(max_length=200, db_index=True, editable=False)
    siret = models.CharField("SIRET", max_length=14, blank=True)
    tva_intra = models.CharField("n° TVA intracommunautaire", max_length=20, blank=True)
    categorie = models.CharField("catégorie", max_length=20, choices=CATEGORIES, default="industriel")
    condition_paiement = models.ForeignKey("core.ConditionPaiement", verbose_name="conditions de paiement", null=True, blank=True, on_delete=models.PROTECT)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    email = models.EmailField("email", blank=True)
    notes = models.TextField("notes", blank=True)
    actif = models.BooleanField("actif", default=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "client"
        ordering = ["raison_sociale"]

    def __str__(self):
        return self.raison_sociale

    def save(self, *args, **kwargs):
        self.nom_normalise = normaliser_nom(self.raison_sociale)
        if not self.code:
            dernier = Client.objects.filter(code__startswith="CLI").order_by("-code").values_list("code", flat=True).first()
            n = int(dernier[3:]) + 1 if dernier and dernier[3:].isdigit() else 1
            self.code = f"CLI{n:04d}"
        super().save(*args, **kwargs)

    def adresse(self, type_):
        qs = self.adresses.filter(type=type_)
        return qs.filter(par_defaut=True).first() or qs.first()

    @property
    def adresse_facturation(self):
        return self.adresse("facturation")

    @property
    def adresse_livraison(self):
        return self.adresse("livraison") or self.adresse("facturation")

    def remise_pour(self, famille_id):
        """Remise applicable : celle de la famille si elle existe, sinon la remise globale (pas de cumul)."""
        remises = {r.famille_id: r.taux for r in self.remises.all()}
        if famille_id in remises:
            return remises[famille_id]
        return remises.get(None, Decimal("0"))


class AdresseClient(models.Model):
    TYPES = [("facturation", "Facturation"), ("livraison", "Livraison")]
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="adresses")
    type = models.CharField("type", max_length=20, choices=TYPES)
    libelle = models.CharField("libellé", max_length=100, blank=True, help_text="ex. Siège, Atelier 2")
    ligne1 = models.CharField("adresse", max_length=200)
    ligne2 = models.CharField("complément", max_length=200, blank=True)
    code_postal = models.CharField("code postal", max_length=10)
    ville = models.CharField("ville", max_length=100)
    pays = models.CharField("pays", max_length=60, default="France")
    par_defaut = models.BooleanField("par défaut", default=True)

    class Meta:
        verbose_name = "adresse"
        ordering = ["type", "-par_defaut", "id"]

    def __str__(self):
        return ", ".join(x for x in [self.libelle, self.ligne1, f"{self.code_postal} {self.ville}"] if x)

    def lignes(self):
        out = [self.ligne1]
        if self.ligne2:
            out.append(self.ligne2)
        out.append(f"{self.code_postal} {self.ville}")
        if self.pays and self.pays.lower() != "france":
            out.append(self.pays)
        return out

    def audit_parent(self):
        return self.client


class ContactClient(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="contacts")
    nom = models.CharField("nom", max_length=150)
    fonction = models.CharField("fonction", max_length=100, blank=True)
    email = models.EmailField("email", blank=True)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    recoit_ar = models.BooleanField("reçoit les AR", default=False)
    recoit_factures = models.BooleanField("reçoit les factures", default=False)

    class Meta:
        verbose_name = "contact"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class RemiseClient(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="remises")
    famille = models.ForeignKey("catalogue.Famille", verbose_name="famille", null=True, blank=True, on_delete=models.CASCADE,
                                help_text="Laisser vide pour une remise sur toutes les familles")
    taux = models.DecimalField("remise %", max_digits=5, decimal_places=2)

    class Meta:
        verbose_name = "remise client"
        constraints = [models.UniqueConstraint(fields=["client", "famille"], nulls_distinct=False, name="remise_unique_client_famille")]

    def __str__(self):
        return f"{self.client} : {self.taux} % sur {self.famille or 'toutes familles'}"

    def audit_parent(self):
        return self.client


class AliasArticleClient(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="alias_articles")
    ref_client = models.CharField("référence du client", max_length=100)
    ref_client_normalisee = models.CharField(max_length=100, editable=False, db_index=True)
    designation_client = models.CharField("désignation du client", max_length=300, blank=True)
    article = models.ForeignKey("catalogue.Article", verbose_name="article", on_delete=models.CASCADE, related_name="alias_clients")

    class Meta:
        verbose_name = "référence client (alias)"
        constraints = [models.UniqueConstraint(fields=["client", "ref_client_normalisee"], name="alias_unique_client_ref")]

    def __str__(self):
        return f"{self.client} : {self.ref_client} → {self.article.ref}"

    def save(self, *args, **kwargs):
        self.ref_client_normalisee = normaliser_ref(self.ref_client)
        super().save(*args, **kwargs)

    def audit_parent(self):
        return self.client


class NomAlternatifClient(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="noms_alternatifs")
    libelle = models.CharField("nom reçu", max_length=200)
    libelle_normalise = models.CharField(max_length=200, unique=True, editable=False)

    class Meta:
        verbose_name = "nom alternatif"

    def __str__(self):
        return f"{self.libelle} → {self.client}"

    def save(self, *args, **kwargs):
        self.libelle_normalise = normaliser_nom(self.libelle)
        super().save(*args, **kwargs)

    def audit_parent(self):
        return self.client
