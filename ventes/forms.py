from django import forms

from core.forms import FormMixin
from tiers.forms import ArticleRefField
from tiers.models import AdresseClient, Client
from ventes.models import Commande


class CommandeForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Commande
        fields = ["client", "ref_client", "date_commande", "date_livraison", "adresse_livraison", "adresse_facturation", "commentaire"]
        widgets = {
            "date_commande": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "date_livraison": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "commentaire": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(actif=True)
        self.fields["client"].required = True
        client = self.instance.client if self.instance.pk else None
        qs = AdresseClient.objects.filter(client=client) if client else AdresseClient.objects.none()
        self.fields["adresse_livraison"].queryset = qs
        self.fields["adresse_facturation"].queryset = qs.filter(type="facturation")
        if not self.instance.pk:
            del self.fields["adresse_livraison"]
            del self.fields["adresse_facturation"]
        if self.instance.pk and self.instance.statut != "brouillon":
            for f in ("client",):
                self.fields[f].disabled = True


class LigneForm(FormMixin, forms.Form):
    article_ref = ArticleRefField(label="Article", required=False,
                                  widget=forms.TextInput(attrs={"list": "liste-articles", "autocomplete": "off", "placeholder": "Référence"}))
    designation = forms.CharField(label="Désignation", required=False, max_length=300)
    quantite = forms.IntegerField(label="Quantité", required=False, min_value=1)
    prix_unitaire_ht = forms.DecimalField(label="PU HT", required=False, min_value=0, max_digits=12, decimal_places=4,
                                          localize=True, help_text="Vide = tarif client")
    conditionnement_accepte = forms.BooleanField(label="Accepter hors conditionnement", required=False)
    retenir = forms.BooleanField(label="Retenir pour ce client", required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["prix_unitaire_ht"].widget.attrs.update({"inputmode": "decimal"})
        self.fields["quantite"].widget.attrs.update({"style": "max-width:6rem"})
