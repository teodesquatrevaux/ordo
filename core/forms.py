from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group

from core.models import ConditionPaiement, Societe, Utilisateur


class FormMixin:
    """Ajoute les classes Bootstrap aux champs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            w = f.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs.setdefault("class", "form-select")
            else:
                w.attrs.setdefault("class", "form-control")


class ConnexionForm(FormMixin, AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True}))
    error_messages = {
        "invalid_login": "Email ou mot de passe incorrect.",
        "inactive": "Ce compte est désactivé.",
    }


class UtilisateurForm(FormMixin, forms.ModelForm):
    role = forms.ModelChoiceField(Group.objects.all(), label="Rôle", empty_label=None)
    mot_de_passe = forms.CharField(label="Mot de passe", required=False, widget=forms.PasswordInput,
                                   help_text="Laisser vide pour ne pas le changer (8 caractères minimum).")

    class Meta:
        model = Utilisateur
        fields = ["email", "nom", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["role"].initial = self.instance.groups.first()
        else:
            self.fields["mot_de_passe"].required = True
            self.fields["mot_de_passe"].help_text = "8 caractères minimum."

    def clean_email(self):
        return self.cleaned_data["email"].lower()

    def clean_mot_de_passe(self):
        mdp = self.cleaned_data.get("mot_de_passe")
        if mdp and len(mdp) < 8:
            raise forms.ValidationError("8 caractères minimum.")
        return mdp

    def save(self, commit=True):
        u = super().save(commit=False)
        if self.cleaned_data.get("mot_de_passe"):
            u.set_password(self.cleaned_data["mot_de_passe"])
        u.save()
        u.groups.set([self.cleaned_data["role"]])
        return u


class SocieteForm(FormMixin, forms.ModelForm):
    class Meta:
        model = Societe
        fields = "__all__"
        widgets = {"mentions_penalites": forms.Textarea(attrs={"rows": 3})}


class ConditionPaiementForm(FormMixin, forms.ModelForm):
    class Meta:
        model = ConditionPaiement
        fields = ["libelle", "jours", "fin_de_mois", "par_defaut"]
