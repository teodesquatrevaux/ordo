import logging
import os
import time

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_wsgi_application()


def chauffer_pdf():
    """Le premier rendu WeasyPrint charge les bibliothèques et indexe les polices (plusieurs secondes).
    Avec gunicorn --preload, on le fait une fois dans le processus maître, avant la création des workers :
    tous en héritent et le premier PDF ouvert par un utilisateur est aussi rapide que les suivants."""
    if os.environ.get("PDF_CHAUFFE", "1") != "1":
        return
    debut = time.monotonic()
    try:
        from weasyprint import HTML
        HTML(string="<html><body style='font-family:DejaVu Sans'><p>Chauffe Comptoir — é à ç €</p>"
                    "<table><tr><td>1</td></tr></table></body></html>").write_pdf()
        logging.getLogger("comptoir").warning("Moteur PDF prêt en %.1f s", time.monotonic() - debut)
    except Exception:  # la chauffe ne doit jamais empêcher le démarrage
        logging.getLogger("comptoir").exception("Chauffe du moteur PDF impossible")


chauffer_pdf()
