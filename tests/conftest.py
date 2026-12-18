from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fichier():
    def lire(nom):
        return (FIXTURES / nom).read_bytes()
    return lire


@pytest.fixture
def base(db, settings, tmp_path):
    """Paramètres, rôles, comptes, catalogue et clients de démo (sans commandes)."""
    settings.MEDIA_ROOT = tmp_path
    from core import demo
    from core.models import Utilisateur

    demo.creer_parametres()
    demo.creer_comptes()
    demo.creer_jeton_demo()
    admin = Utilisateur.objects.get(email="admin@demo.test")
    demo.creer_catalogue(admin)
    demo.creer_clients()
    return demo


@pytest.fixture
def adv(base):
    from core.models import Utilisateur
    return Utilisateur.objects.get(email="adv@demo.test")


@pytest.fixture
def magasin(base):
    from core.models import Utilisateur
    return Utilisateur.objects.get(email="magasin@demo.test")
