from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models, transaction
from django.utils import timezone

ROLES = ["Administrateur", "ADV", "Magasin", "Comptabilité"]


class UtilisateurManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("L'email est obligatoire")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra)


class Utilisateur(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField("email", unique=True)
    nom = models.CharField("nom", max_length=150, blank=True)
    is_active = models.BooleanField("actif", default=True)
    is_staff = models.BooleanField("accès admin Django", default=False)
    date_joined = models.DateTimeField("créé le", default=timezone.now)

    objects = UtilisateurManager()
    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"

    class Meta:
        verbose_name = "utilisateur"
        ordering = ["email"]

    def __str__(self):
        return self.nom or self.email

    @property
    def role(self):
        g = self.groups.first()
        return g.name if g else ("Superutilisateur" if self.is_superuser else "")


class Droits(models.Model):
    """Modèle sans table : porte la liste des droits attribuables aux rôles."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [
            ("voir_articles", "Articles : consulter"),
            ("gerer_articles", "Articles : créer, modifier, prix"),
            ("importer_catalogue", "Articles : importer le catalogue CSV"),
            ("voir_clients", "Clients : consulter"),
            ("gerer_clients", "Clients : créer, modifier, remises, alias"),
            ("voir_commandes", "Commandes : consulter"),
            ("gerer_commandes", "Commandes : créer, modifier, confirmer, annuler"),
            ("importer_ordo", "Import Ordo : importer et contrôler"),
            ("forcer_doublon", "Import Ordo : forcer la création d'un doublon"),
            ("voir_stock", "Stock : consulter"),
            ("gerer_stock", "Stock : mouvements et corrections"),
            ("gerer_expeditions", "Expéditions : bons de livraison"),
            ("voir_achats", "Achats : consulter"),
            ("gerer_achats", "Achats : commandes fournisseurs et réceptions"),
            ("voir_factures", "Facturation : consulter"),
            ("gerer_factures", "Facturation : factures, avoirs, règlements"),
            ("voir_audit", "Journal d'audit : consulter"),
            ("administrer", "Administration : utilisateurs, droits, paramètres"),
        ]


class ConditionPaiement(models.Model):
    libelle = models.CharField("libellé", max_length=100, unique=True)
    jours = models.PositiveIntegerField("nombre de jours", default=30)
    fin_de_mois = models.BooleanField("fin de mois", default=False)
    par_defaut = models.BooleanField("par défaut", default=False)

    class Meta:
        verbose_name = "condition de paiement"
        verbose_name_plural = "conditions de paiement"
        ordering = ["jours", "libelle"]

    def __str__(self):
        return self.libelle

    @classmethod
    def defaut(cls):
        return cls.objects.filter(par_defaut=True).first() or cls.objects.first()


class Societe(models.Model):
    """Société émettrice des documents (une seule fiche)."""

    raison_sociale = models.CharField("raison sociale", max_length=200, default="Ma société")
    forme_juridique = models.CharField("forme juridique", max_length=50, blank=True, default="SAS")
    capital = models.CharField("capital social", max_length=50, blank=True)
    siret = models.CharField("SIRET", max_length=14, blank=True)
    tva_intra = models.CharField("n° TVA intracommunautaire", max_length=20, blank=True)
    rcs = models.CharField("RCS", max_length=100, blank=True)
    code_ape = models.CharField("code APE", max_length=10, blank=True)
    adresse = models.CharField("adresse", max_length=200, blank=True)
    code_postal = models.CharField("code postal", max_length=10, blank=True)
    ville = models.CharField("ville", max_length=100, blank=True)
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    email = models.EmailField("email", blank=True)
    site_web = models.CharField("site web", max_length=100, blank=True)
    iban = models.CharField("IBAN", max_length=40, blank=True)
    bic = models.CharField("BIC", max_length=15, blank=True)
    banque = models.CharField("banque", max_length=100, blank=True)
    logo = models.ImageField("logo", upload_to="logo/", blank=True)
    mentions_penalites = models.TextField(
        "mentions de pénalités",
        default=(
            "En cas de retard de paiement, des pénalités sont exigibles au taux de la BCE majoré de 10 points, "
            "ainsi qu'une indemnité forfaitaire pour frais de recouvrement de 40 € (art. L441-10 du Code de commerce). "
            "Pas d'escompte pour paiement anticipé."
        ),
    )
    pied_de_page = models.CharField("pied de page des documents", max_length=300, blank=True)
    # Comptabilité (export CSV)
    journal_ventes = models.CharField("code journal des ventes", max_length=5, default="VT")
    journal_banque = models.CharField("code journal de banque", max_length=5, default="BQ")
    compte_clients = models.CharField("compte collectif clients", max_length=10, default="411000")
    compte_ventes = models.CharField("compte de ventes de marchandises", max_length=10, default="707000")
    compte_tva_20 = models.CharField("compte TVA collectée 20 %", max_length=10, default="445712")
    compte_tva_10 = models.CharField("compte TVA collectée 10 %", max_length=10, default="445711")
    compte_tva_55 = models.CharField("compte TVA collectée 5,5 %", max_length=10, default="445715")
    compte_banque = models.CharField("compte de banque", max_length=10, default="512000")

    class Meta:
        verbose_name = "société"

    def __str__(self):
        return self.raison_sociale

    @classmethod
    def get(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create()


class Sequence(models.Model):
    """Compteur de numérotation continue par type de document et par année."""

    code = models.CharField(max_length=10)
    annee = models.PositiveIntegerField()
    dernier = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("code", "annee")]

    @classmethod
    def suivant(cls, code, annee=None):
        """Renvoie le prochain numéro (ex. CC-2026-00042) sans trou ni doublon (verrou en base)."""
        annee = annee or timezone.localdate().year
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(code=code, annee=annee)
            seq.dernier += 1
            seq.save(update_fields=["dernier"])
            return f"{code}-{annee}-{seq.dernier:05d}"


class JournalAudit(models.Model):
    ACTIONS = [
        ("creation", "Création"),
        ("modification", "Modification"),
        ("suppression", "Suppression"),
        ("action", "Action"),
    ]
    date = models.DateTimeField("date", default=timezone.now, db_index=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    utilisateur_libelle = models.CharField("utilisateur", max_length=200, blank=True)
    origine = models.CharField("origine", max_length=20, default="écran")
    action = models.CharField("action", max_length=20, choices=ACTIONS)
    objet_type = models.CharField("type d'objet", max_length=50, db_index=True)
    objet_id = models.CharField(max_length=50)
    objet_libelle = models.CharField("objet", max_length=250)
    parent_type = models.CharField(max_length=50, blank=True, db_index=True)
    parent_id = models.CharField(max_length=50, blank=True)
    changements = models.JSONField("changements", default=dict, blank=True)
    message = models.CharField("message", max_length=500, blank=True)

    class Meta:
        verbose_name = "entrée du journal d'audit"
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["objet_type", "objet_id"]), models.Index(fields=["parent_type", "parent_id"])]

    def __str__(self):
        return f"{self.date:%d/%m/%Y %H:%M} {self.utilisateur_libelle} {self.action} {self.objet_libelle}"
