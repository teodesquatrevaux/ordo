from django.conf import settings
from django.db import models


class LotImport(models.Model):
    STATUTS = [
        ("a_controler", "À contrôler"),
        ("partiel", "Partiellement validé"),
        ("valide", "Validé"),
        ("rejete", "Rejeté (fichier illisible)"),
    ]
    SOURCES = [("ecran", "Écran"), ("api", "API")]

    numero = models.CharField("n° de lot", max_length=30, unique=True)
    date = models.DateTimeField("date", auto_now_add=True, db_index=True)
    source = models.CharField("source", max_length=10, choices=SOURCES, default="ecran")
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    nom_fichier = models.CharField("fichier", max_length=255)
    fichier = models.FileField("fichier original", upload_to="imports/%Y/%m/", blank=True)
    empreinte = models.CharField("SHA-256", max_length=64, db_index=True)
    statut = models.CharField("statut", max_length=20, choices=STATUTS, default="a_controler")
    nb_commandes = models.PositiveIntegerField("commandes créées", default=0)
    nb_lignes = models.PositiveIntegerField("lignes", default=0)
    nb_a_verifier = models.PositiveIntegerField("lignes à vérifier", default=0)
    nb_clients_inconnus = models.PositiveIntegerField("clients inconnus", default=0)
    nb_doublons = models.PositiveIntegerField("doublons", default=0)
    erreurs = models.JSONField("erreurs de format", default=list, blank=True)
    avertissements = models.JSONField("avertissements", default=list, blank=True)
    # Commandes du fichier non créées car déjà importées : données gardées pour un éventuel « forcer la création »
    doublons = models.JSONField(default=list, blank=True)
    duree_ms = models.PositiveIntegerField("durée (ms)", default=0)

    class Meta:
        verbose_name = "lot d'import Ordo"
        verbose_name_plural = "lots d'import Ordo"
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.numero} ({self.nom_fichier})"

    def mettre_a_jour_statut(self):
        if self.statut == "rejete":
            return
        cmds = list(self.commandes.all())
        brouillons = [c for c in cmds if c.statut == "brouillon"]
        en_attente = [d for d in self.doublons if not d.get("force")]
        actives = [c for c in cmds if c.statut != "annulee"]
        if not brouillons and not en_attente:
            self.statut = "valide"
        elif len(brouillons) < len(actives) or (cmds and not brouillons):
            self.statut = "partiel"
        else:
            self.statut = "a_controler"
        self.nb_commandes = len(cmds)
        self.nb_a_verifier = sum(c.nb_a_verifier for c in brouillons)
        self.nb_clients_inconnus = sum(1 for c in brouillons if c.client_id is None)
        self.save(update_fields=["statut", "nb_commandes", "nb_a_verifier", "nb_clients_inconnus"])
