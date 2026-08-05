"""
Formulaires de connexion et de gestion des comptes.

Tous les libellés et messages d'erreur sont en français et compréhensibles
par un utilisateur non technique (§10).
"""

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from comptes.models import Utilisateur


class ConnexionForm(AuthenticationForm):
    username = forms.EmailField(
        label='Adresse e-mail',
        widget=forms.EmailInput(attrs={'autofocus': True, 'autocomplete': 'email'}),
    )
    password = forms.CharField(
        label='Mot de passe',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
    )

    error_messages = {
        'invalid_login': "Adresse e-mail ou mot de passe incorrect.",
        'inactive': "Ce compte a été désactivé. Contactez l'administrateur.",
    }


class PorteeProjetsMixin(forms.ModelForm):
    """
    Champ « projets attribués » commun à la création et à la modification d'un
    compte, avec la règle métier associée : un rôle à portée restreinte doit
    être rattaché à au moins un projet, sinon le compte ne voit rien (§3).
    """

    projets = forms.ModelMultipleChoiceField(
        queryset=None,
        required=False,
        label='Projets attribués',
        widget=forms.CheckboxSelectMultiple,
        help_text="Sans effet pour les rôles Administrateur et Coordination, "
                  "qui ont accès à tous les projets.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from suivi.models import Projet

        self.fields['projets'].queryset = Projet.objects.filter(actif=True)
        if self.instance.pk:
            self.fields['projets'].initial = Projet.objects.filter(
                utilisateurs_attribues__utilisateur=self.instance
            )

    def clean(self):
        donnees = super().clean()
        role = donnees.get('role')
        projets = donnees.get('projets')
        if role in (Utilisateur.Role.PROJET, Utilisateur.Role.LECTEUR) and not projets:
            self.add_error(
                'projets',
                "Un utilisateur ayant le rôle « Projet » ou « Lecteur » doit être "
                "rattaché à au moins un projet, sinon il ne verra aucun dossier.",
            )
        return donnees


class UtilisateurCreationForm(PorteeProjetsMixin, UserCreationForm):
    """Création d'un compte par l'administrateur, avec attribution des projets."""

    class Meta:
        model = Utilisateur
        fields = ['email', 'nom_complet', 'role', 'notifications_actives']
        labels = {
            'email': 'Adresse e-mail',
            'nom_complet': 'Nom complet',
            'role': 'Rôle',
            'notifications_actives': 'Recevoir les notifications par e-mail',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['password1'].label = 'Mot de passe'
        self.fields['password2'].label = 'Confirmer le mot de passe'


class UtilisateurModificationForm(PorteeProjetsMixin):
    """Modification d'un compte existant. Le mot de passe se réinitialise à part."""

    class Meta:
        model = Utilisateur
        fields = ['email', 'nom_complet', 'role', 'is_active', 'notifications_actives']
        labels = {
            'email': 'Adresse e-mail',
            'nom_complet': 'Nom complet',
            'role': 'Rôle',
            'is_active': 'Compte actif',
            'notifications_actives': 'Recevoir les notifications par e-mail',
        }


class ReinitialisationMotDePasseForm(forms.Form):
    """
    Réinitialisation par l'administrateur (§8) : pas d'envoi de lien par e-mail,
    l'administrateur définit un mot de passe provisoire qu'il communique
    directement à l'utilisateur.
    """

    nouveau_mot_de_passe = forms.CharField(
        label='Nouveau mot de passe',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )
    confirmation = forms.CharField(
        label='Confirmer le nouveau mot de passe',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )

    def __init__(self, utilisateur, *args, **kwargs):
        self.utilisateur = utilisateur
        super().__init__(*args, **kwargs)

    def clean(self):
        donnees = super().clean()
        mot_de_passe = donnees.get('nouveau_mot_de_passe')
        confirmation = donnees.get('confirmation')
        if mot_de_passe and confirmation and mot_de_passe != confirmation:
            self.add_error('confirmation', "Les deux mots de passe ne correspondent pas.")
        if mot_de_passe:
            from django.contrib.auth.password_validation import validate_password
            from django.core.exceptions import ValidationError

            try:
                validate_password(mot_de_passe, self.utilisateur)
            except ValidationError as erreur:
                self.add_error('nouveau_mot_de_passe', erreur)
        return donnees
