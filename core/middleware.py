from core.audit import contexte_audit


class AuditMiddleware:
    """Rattache chaque modification faite depuis l'interface à l'utilisateur connecté."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with contexte_audit(request=request, origine="écran"):
            return self.get_response(request)
