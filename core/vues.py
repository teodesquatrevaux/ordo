"""Outils communs aux vues : droits, pagination, filtres."""
from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator


def droit(*codes):
    """Exige au moins un des droits core.<code> ; sinon 403."""
    def deco(vue):
        @wraps(vue)
        def inner(request, *args, **kwargs):
            if not any(request.user.has_perm(f"core.{c}") for c in codes):
                raise PermissionDenied
            return vue(request, *args, **kwargs)
        return inner
    return deco


def paginer(request, qs, par_page=50):
    page = Paginator(qs, par_page).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    page.params = params.urlencode()
    return page


def erreur_metier(request, e):
    messages.error(request, str(e))
