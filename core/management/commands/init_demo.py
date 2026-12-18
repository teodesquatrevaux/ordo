from django.core.management.base import BaseCommand

from core.demo import COMPTES, JETON_API_DEMO, MOT_DE_PASSE_DEMO, initialiser
from core.models import Utilisateur


class Command(BaseCommand):
    help = "Crée les rôles, un compte de démo par rôle et les données de démonstration."

    def add_arguments(self, parser):
        parser.add_argument("--si-vide", action="store_true", help="Ne fait rien si des utilisateurs existent déjà.")
        parser.add_argument("--sans-donnees", action="store_true", help="Rôles, comptes et paramètres seulement.")

    def handle(self, *args, si_vide=False, sans_donnees=False, **kw):
        if si_vide and Utilisateur.objects.exists():
            self.stdout.write("Base déjà initialisée : rien à faire.")
            return
        initialiser(avec_donnees=not sans_donnees)
        self.stdout.write(self.style.SUCCESS("Données de démo créées. Comptes (mot de passe « %s ») :" % MOT_DE_PASSE_DEMO))
        for email, nom, role in COMPTES:
            self.stdout.write(f"  {role:<14} {email}")
        if not sans_donnees:
            self.stdout.write(f"  Jeton API du compte technique Ordo (démo) : {JETON_API_DEMO}")
