def erp(request):
    from core.models import Societe
    ctx = {"societe": None}
    if request.user.is_authenticated:
        ctx["societe"] = Societe.objects.first()
    return ctx
