from django import forms

from catalogue.models import Article, Famille
from core.forms import FormMixin


class ArticleForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Article
        fields = ["ref", "designation", "famille", "page", "unite_vente", "pack_size", "pack_info", "prix_achat_ht",
                  "prix_vente_ht", "taux_tva", "fournisseur", "ref_fournisseur", "seuil_alerte", "verification", "actif"]


class FamilleForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Famille
        fields = ["libelle"]


class FichierForm(FormMixin, forms.Form):
    fichier = forms.FileField(label="Fichier CSV")
