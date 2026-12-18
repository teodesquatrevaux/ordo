from django import forms

from catalogue.models import Article
from core.forms import FormMixin
from tiers.models import AdresseClient, AliasArticleClient, Client, ContactClient, Fournisseur, NomAlternatifClient, RemiseClient


class ClientForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Client
        fields = ["raison_sociale", "categorie", "siret", "tva_intra", "condition_paiement", "telephone", "email", "notes", "actif"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def clean_siret(self):
        s = (self.cleaned_data.get("siret") or "").replace(" ", "")
        if s and (len(s) != 14 or not s.isdigit()):
            raise forms.ValidationError("Le SIRET comporte 14 chiffres.")
        return s

    def clean_raison_sociale(self):
        from core.texte import normaliser_nom
        nom = self.cleaned_data["raison_sociale"].strip()
        doublon = Client.objects.filter(nom_normalise=normaliser_nom(nom)).exclude(pk=self.instance.pk).first()
        if doublon:
            raise forms.ValidationError(f"Un client porte déjà ce nom : {doublon} ({doublon.code}).")
        return nom


class ClientCreationForm(ClientForm):
    """Création avec une première adresse de facturation."""
    ligne1 = forms.CharField(label="Adresse", max_length=200, required=False)
    code_postal = forms.CharField(label="Code postal", max_length=10, required=False)
    ville = forms.CharField(label="Ville", max_length=100, required=False)

    def save(self, commit=True):
        c = super().save(commit)
        if self.cleaned_data.get("ligne1") and self.cleaned_data.get("ville"):
            AdresseClient.objects.create(client=c, type="facturation", libelle="Siège", ligne1=self.cleaned_data["ligne1"],
                                         code_postal=self.cleaned_data.get("code_postal", ""), ville=self.cleaned_data["ville"])
        return c


class AdresseForm(FormMixin, forms.ModelForm):
    class Meta:
        model = AdresseClient
        fields = ["type", "libelle", "ligne1", "ligne2", "code_postal", "ville", "pays", "par_defaut"]


class ContactForm(FormMixin, forms.ModelForm):
    class Meta:
        model = ContactClient
        fields = ["nom", "fonction", "email", "telephone", "recoit_ar", "recoit_factures"]


class RemiseForm(FormMixin, forms.ModelForm):
    class Meta:
        model = RemiseClient
        fields = ["famille", "taux"]

    def __init__(self, *args, client=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.client = client
        self.fields["famille"].empty_label = "Toutes familles (remise globale)"

    def clean_taux(self):
        t = self.cleaned_data["taux"]
        if t < 0 or t >= 100:
            raise forms.ValidationError("Entre 0 et 99,99 %.")
        return t

    def clean(self):
        d = super().clean()
        qs = RemiseClient.objects.filter(client=self.client, famille=d.get("famille")).exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Une remise existe déjà pour cette famille.")
        return d


class ArticleRefField(forms.CharField):
    """Saisie d'un article par sa référence (liste de suggestions « ref — désignation »)."""

    def clean(self, value):
        value = super().clean(value)
        if not value:
            return None
        ref = value.split(" — ")[0].strip()
        a = Article.objects.filter(ref__iexact=ref).first()
        if a is None:
            raise forms.ValidationError(f"Référence « {ref} » introuvable dans le catalogue.")
        return a


class AliasForm(FormMixin, forms.ModelForm):
    article_ref = ArticleRefField(label="Article", widget=forms.TextInput(attrs={"list": "liste-articles", "autocomplete": "off"}))

    class Meta:
        model = AliasArticleClient
        fields = ["ref_client", "designation_client"]

    def __init__(self, *args, client=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.client = client
        if self.instance.pk:
            self.fields["article_ref"].initial = self.instance.article.ref

    def clean(self):
        from core.texte import normaliser_ref
        d = super().clean()
        n = normaliser_ref(d.get("ref_client", ""))
        if AliasArticleClient.objects.filter(client=self.client, ref_client_normalisee=n).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Cette référence client existe déjà.")
        return d

    def save(self, commit=True):
        self.instance.article = self.cleaned_data["article_ref"]
        return super().save(commit)


class NomAlternatifForm(FormMixin, forms.ModelForm):
    class Meta:
        model = NomAlternatifClient
        fields = ["libelle"]

    def clean_libelle(self):
        from core.texte import normaliser_nom
        lib = self.cleaned_data["libelle"]
        n = normaliser_nom(lib)
        if NomAlternatifClient.objects.filter(libelle_normalise=n).exclude(pk=self.instance.pk).exists() or Client.objects.filter(nom_normalise=n).exists():
            raise forms.ValidationError("Ce nom est déjà rattaché à un client.")
        return lib


class FournisseurForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Fournisseur
        fields = ["code", "raison_sociale", "siret", "contact", "email", "telephone", "adresse", "delai_jours", "conditions", "actif"]
