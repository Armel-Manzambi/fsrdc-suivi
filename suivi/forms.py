"""
Formulaires de saisie et de filtrage des dossiers.

Les contrôles de §7.1 sont appliqués côté serveur (§8) : cohérence des dates,
référence unique par projet, dates non aberrantes. Le navigateur peut aider,
il ne décide de rien.
"""

import datetime
from pathlib import Path

from django import forms
from django.conf import settings
from django.utils import timezone

from comptes import permissions
from suivi.models import Dossier, Parametre, PieceJointe, Projet, Relance, Soumission
from suivi.statuts import LIBELLES, ORDRE_AFFICHAGE

# Extensions acceptées, recoupées avec le type MIME déclaré (§4).
EXTENSIONS_AUTORISEES = {'.pdf', '.docx', '.xlsx', '.png', '.jpg', '.jpeg'}

# Une date d'il y a plus de dix ans ou dans plus de dix ans est presque
# toujours une faute de frappe sur l'année (2016 pour 2026, par exemple).
MARGE_ANNEES_ABERRANTES = 10


class DateFrancaiseField(forms.DateField):
    """
    Champ date au format jj/mm/aaaa (§8), avec sélecteur natif du navigateur.

    Le widget `date` impose la valeur au format ISO dans le HTML ; le
    navigateur l'affiche selon la locale de l'utilisateur. On accepte en outre
    la saisie manuelle en jj/mm/aaaa pour les navigateurs sans sélecteur.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('input_formats', ['%Y-%m-%d', '%d/%m/%Y'])
        kwargs.setdefault('widget', forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
        super().__init__(**kwargs)


class DossierForm(forms.ModelForm):
    """
    Création et modification d'un dossier.

    Le champ « projet » est restreint à la portée de l'utilisateur : sans cela,
    un utilisateur PROJET pourrait créer un dossier dans un projet qu'il ne voit
    pas en manipulant la valeur envoyée (§3).
    """

    date_publication = DateFrancaiseField(label='Date de publication', required=False)
    date_expiration = DateFrancaiseField(label="Date d'expiration", required=False)
    date_fin_evaluation = DateFrancaiseField(label="Date de fin d'évaluation", required=False)

    class Meta:
        model = Dossier
        fields = [
            'projet', 'type', 'intitule', 'reference',
            'date_publication', 'date_expiration', 'date_fin_evaluation',
            'responsable', 'observations',
        ]
        labels = {
            'projet': 'Projet',
            'type': 'Type de dossier',
            'intitule': 'Intitulé',
            'reference': 'Référence',
            'responsable': 'Responsable assigné',
            'observations': 'Observations',
        }
        widgets = {
            'observations': forms.Textarea(attrs={'rows': 4}),
        }

    def __init__(self, *args, utilisateur=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.utilisateur = utilisateur

        if utilisateur is not None:
            self.fields['projet'].queryset = permissions.projets_visibles(utilisateur).filter(
                actif=True
            )
            from comptes.models import Utilisateur

            self.fields['responsable'].queryset = Utilisateur.objects.filter(is_active=True)

        self.fields['responsable'].empty_label = 'Non assigné'
        self.fields['reference'].help_text = 'Doit être unique au sein du projet.'

    def _date_aberrante(self, valeur):
        aujourdhui = timezone.localdate()
        limite = datetime.timedelta(days=365 * MARGE_ANNEES_ABERRANTES)
        return valeur < aujourdhui - limite or valeur > aujourdhui + limite

    def clean(self):
        donnees = super().clean()

        publication = donnees.get('date_publication')
        expiration = donnees.get('date_expiration')
        fin_evaluation = donnees.get('date_fin_evaluation')

        # Dates non aberrantes (§7.1) — attrape les fautes de frappe sur l'année.
        for champ in ('date_publication', 'date_expiration', 'date_fin_evaluation'):
            valeur = donnees.get(champ)
            if valeur and self._date_aberrante(valeur):
                self.add_error(
                    champ,
                    f"Cette date semble erronée (plus de {MARGE_ANNEES_ABERRANTES} ans "
                    "d'écart avec aujourd'hui). Vérifiez l'année.",
                )

        # Chronologie du cycle de vie (§5) : chaque étape suit la précédente.
        if publication and expiration and expiration <= publication:
            self.add_error(
                'date_expiration',
                "La date d'expiration doit être postérieure à la date de publication.",
            )
        if expiration and fin_evaluation and fin_evaluation < expiration:
            self.add_error(
                'date_fin_evaluation',
                "L'évaluation ne peut pas se terminer avant l'expiration de l'avis.",
            )
        # La chronologie du cycle bailleur (envoi, réaction, resoumission) est
        # contrôlée par les formulaires de soumission, plus bas.

        # Référence unique par projet (§4) — message explicite plutôt que
        # l'erreur d'intégrité brute de la base.
        projet = donnees.get('projet')
        reference = donnees.get('reference')
        if projet and reference:
            doublons = Dossier.objects.filter(projet=projet, reference=reference)
            if self.instance.pk:
                doublons = doublons.exclude(pk=self.instance.pk)
            if doublons.exists():
                self.add_error(
                    'reference',
                    f"La référence « {reference} » est déjà utilisée par un autre dossier "
                    f"du projet {projet.code}.",
                )

        return donnees


class TransmissionForm(forms.ModelForm):
    """
    Transmission du dossier au bailleur — première soumission ou resoumission
    après un rejet. Le numéro est attribué par la vue, jamais saisi.
    """

    date_envoi = DateFrancaiseField(label='Date d’envoi au bailleur')

    class Meta:
        model = Soumission
        fields = ['date_envoi']

    def __init__(self, *args, dossier=None, precedente=None, **kwargs):
        self.dossier = dossier
        self.precedente = precedente
        super().__init__(*args, **kwargs)

    def clean_date_envoi(self):
        date_envoi = self.cleaned_data['date_envoi']

        if date_envoi > timezone.localdate():
            raise forms.ValidationError("La date d’envoi ne peut pas être dans le futur.")

        if self.dossier and self.dossier.date_fin_evaluation:
            if date_envoi < self.dossier.date_fin_evaluation:
                raise forms.ValidationError(
                    "L’envoi au bailleur ne peut pas précéder la fin de l’évaluation "
                    f"({self.dossier.date_fin_evaluation:%d/%m/%Y})."
                )

        # Contrôle repris de l'outil actuel : une resoumission ne peut pas être
        # antérieure au rejet qui l'a motivée.
        if self.precedente and self.precedente.date_reaction:
            if date_envoi < self.precedente.date_reaction:
                raise forms.ValidationError(
                    "La date de resoumission est antérieure à la date de rejet "
                    f"({self.precedente.date_reaction:%d/%m/%Y})."
                )

        return date_envoi


class ReactionBailleurForm(forms.ModelForm):
    """Enregistrement de la réaction du bailleur sur la soumission courante."""

    date_reaction = DateFrancaiseField(label='Date de réaction du bailleur')

    class Meta:
        model = Soumission
        fields = ['date_reaction', 'issue', 'motif_rejet']
        labels = {'issue': 'Issue', 'motif_rejet': 'Motif du rejet / observations du bailleur'}
        widgets = {'motif_rejet': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['issue'].required = True
        self.fields['issue'].empty_label = '— à préciser —'

    def clean_date_reaction(self):
        date_reaction = self.cleaned_data['date_reaction']
        if date_reaction > timezone.localdate():
            raise forms.ValidationError("La date de réaction ne peut pas être dans le futur.")
        if date_reaction < self.instance.date_envoi:
            raise forms.ValidationError(
                "La réaction du bailleur ne peut pas précéder l’envoi du dossier "
                f"({self.instance.date_envoi:%d/%m/%Y})."
            )
        return date_reaction

    def clean(self):
        donnees = super().clean()
        # Le motif est ce qui rend un rejet exploitable : sans lui, personne ne
        # sait quoi corriger avant de resoumettre.
        if donnees.get('issue') == Dossier.Issue.REJETE and not donnees.get('motif_rejet'):
            self.add_error(
                'motif_rejet',
                "Renseignez le motif du rejet : il sert de base à la correction "
                "avant resoumission.",
            )
        return donnees


class ProjetForm(forms.ModelForm):
    """
    Création et modification d'un projet, avec ses délais propres (§6, §7.1).

    Les quatre délais sont présentés comme des champs facultatifs du projet
    plutôt que comme des lignes `Parametre` à saisir séparément : demander à un
    utilisateur de comprendre une table clé/valeur pour régler un délai serait
    exactement l'« intervention technique » que §7.1 veut éviter. La conversion
    en `Parametre` est faite à l'enregistrement.
    """

    DELAIS = [
        ('delai_avant_evaluation', Parametre.Cle.DELAI_AVANT_EVALUATION,
         "Délai avant évaluation (jours)",
         "Après l'expiration d'un avis, temps laissé avant que l'évaluation ne "
         "soit signalée comme à lancer."),
        ('delai_relance_bailleur', Parametre.Cle.DELAI_RELANCE_BAILLEUR,
         'Délai de relance du bailleur (jours)',
         "Sans réaction du bailleur passé ce délai, le dossier passe en alerte."),
        ('preavis_expiration', Parametre.Cle.PREAVIS_EXPIRATION,
         "Préavis avant expiration (jours)",
         "Combien de jours à l'avance signaler qu'un avis va expirer."),
        ('delai_correction_resoumission', Parametre.Cle.DELAI_CORRECTION_RESOUMISSION,
         'Délai de correction après rejet (jours)',
         "Après un rejet du bailleur, temps laissé pour corriger et resoumettre."),
    ]

    class Meta:
        model = Projet
        fields = ['code', 'libelle', 'bailleur', 'actif']
        labels = {
            'code': 'Sigle',
            'libelle': 'Libellé complet',
            'bailleur': 'Bailleur',
            'actif': 'Projet actif',
        }
        help_texts = {
            'code': "Sigle court et unique, par exemple PAGDC. Il apparaît dans "
                    "les listes et les exports.",
            'actif': "Un projet inactif reste consultable, mais n'est plus proposé "
                     "à la création de dossiers.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for nom, cle, libelle, aide in self.DELAIS:
            self.fields[nom] = forms.IntegerField(
                label=libelle, required=False, min_value=0, max_value=365,
                help_text=aide,
            )

        if self.instance.pk:
            surcharges = {
                p.cle: p.valeur
                for p in Parametre.objects.filter(projet=self.instance)
            }
            for nom, cle, _, _ in self.DELAIS:
                if cle in surcharges:
                    try:
                        self.fields[nom].initial = int(surcharges[cle])
                    except (TypeError, ValueError):
                        pass

        # Rappelle la valeur qui s'appliquera si le champ est laissé vide.
        from suivi.statuts import delais_par_defaut

        defauts = delais_par_defaut()
        globaux = {
            p.cle: p.valeur
            for p in Parametre.objects.filter(projet__isnull=True)
        }
        correspondance = {
            Parametre.Cle.DELAI_AVANT_EVALUATION: defauts.avant_evaluation,
            Parametre.Cle.DELAI_RELANCE_BAILLEUR: defauts.relance_bailleur,
            Parametre.Cle.PREAVIS_EXPIRATION: defauts.preavis_expiration,
            Parametre.Cle.DELAI_CORRECTION_RESOUMISSION: defauts.correction_resoumission,
        }
        for nom, cle, _, aide in self.DELAIS:
            valeur = globaux.get(cle, correspondance[cle])
            self.fields[nom].help_text = (
                f'{aide} Laisser vide pour utiliser la valeur générale ({valeur} jours).'
            )

    def clean_code(self):
        code = self.cleaned_data['code'].strip().upper()
        doublons = Projet.objects.filter(code__iexact=code)
        if self.instance.pk:
            doublons = doublons.exclude(pk=self.instance.pk)
        if doublons.exists():
            raise forms.ValidationError(f'Le sigle « {code} » est déjà utilisé.')
        return code

    def enregistrer_delais(self, projet):
        """
        Aligne les lignes `Parametre` du projet sur les champs du formulaire.

        Un champ vidé supprime la surcharge : le projet revient à la valeur
        générale, ce qui est le comportement attendu et évite de laisser
        traîner un réglage invisible.
        """
        for nom, cle, _, _ in self.DELAIS:
            valeur = self.cleaned_data.get(nom)
            if valeur is None:
                Parametre.objects.filter(projet=projet, cle=cle).delete()
            else:
                Parametre.objects.update_or_create(
                    projet=projet, cle=cle, defaults={'valeur': str(valeur)}
                )


class PieceJointeForm(forms.ModelForm):
    """
    Dépôt d'une pièce jointe (§7.2.4) : avis publié, rapport d'évaluation,
    courrier de transmission, avis de non-objection.

    Le type et la taille sont contrôlés **côté serveur** : l'attribut `accept`
    du navigateur est un confort, il ne protège de rien.
    """

    class Meta:
        model = PieceJointe
        fields = ['fichier']
        labels = {'fichier': 'Fichier'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fichier'].widget.attrs['accept'] = (
            '.pdf,.docx,.xlsx,.png,.jpg,.jpeg'
        )
        self.fields['fichier'].help_text = (
            f'PDF, Word, Excel ou image, {settings.PIECES_JOINTES_TAILLE_MAX_MO} Mo maximum.'
        )

    def clean_fichier(self):
        fichier = self.cleaned_data['fichier']

        taille_max = settings.PIECES_JOINTES_TAILLE_MAX_MO * 1024 * 1024
        if fichier.size > taille_max:
            raise forms.ValidationError(
                f'Ce fichier pèse {fichier.size / 1024 / 1024:.1f} Mo. '
                f'La taille maximale autorisée est de '
                f'{settings.PIECES_JOINTES_TAILLE_MAX_MO} Mo.'
            )
        if fichier.size == 0:
            raise forms.ValidationError('Ce fichier est vide.')

        # Le type déclaré par le navigateur n'est pas fiable : on le recoupe
        # avec l'extension, et on refuse si l'un des deux n'est pas autorisé.
        type_mime = getattr(fichier, 'content_type', '') or ''
        extension = Path(fichier.name).suffix.lower()

        if extension not in EXTENSIONS_AUTORISEES:
            raise forms.ValidationError(
                f'Les fichiers « {extension or "sans extension"} » ne sont pas acceptés. '
                'Formats autorisés : PDF, Word (.docx), Excel (.xlsx), images.'
            )
        if type_mime and type_mime not in settings.PIECES_JOINTES_TYPES_AUTORISES:
            raise forms.ValidationError(
                'Le type de ce fichier ne correspond pas aux formats autorisés '
                '(PDF, Word, Excel, images).'
            )
        return fichier


class ArchivageForm(forms.Form):
    """L'archivage remplace la suppression : le motif est obligatoire (§7.1)."""

    motif = forms.CharField(
        label="Motif de l'archivage",
        max_length=255,
        widget=forms.TextInput(
            attrs={'placeholder': 'Ex. : marché attribué, avis annulé, doublon…'}
        ),
        help_text="Ce motif est conservé dans le journal d'audit.",
    )


class RelanceForm(forms.ModelForm):
    """Traçabilité des relances auprès du bailleur (§7.2.5)."""

    date = DateFrancaiseField(label='Date de la relance')

    class Meta:
        model = Relance
        fields = ['date', 'canal', 'commentaire']
        labels = {'canal': 'Canal', 'commentaire': 'Commentaire'}
        widgets = {'commentaire': forms.Textarea(attrs={'rows': 3})}

    def clean_date(self):
        date = self.cleaned_data['date']
        if date > timezone.localdate():
            raise forms.ValidationError("Une relance ne peut pas être datée dans le futur.")
        return date


class FiltreDossiersForm(forms.Form):
    """
    Filtres de la liste (§7.1). Tous les champs sont facultatifs.

    Le champ « projet » est lui aussi restreint à la portée : proposer des
    projets inaccessibles révélerait leur existence.
    """

    recherche = forms.CharField(
        label='Recherche',
        required=False,
        widget=forms.TextInput(
            attrs={'placeholder': 'Intitulé, référence ou observations…', 'type': 'search'}
        ),
    )
    projet = forms.ModelChoiceField(
        label='Projet', queryset=Projet.objects.none(), required=False, empty_label='Tous'
    )
    type = forms.ChoiceField(label='Type', required=False, choices=[])
    statut = forms.ChoiceField(label='Statut', required=False, choices=[])
    responsable = forms.ModelChoiceField(
        label='Responsable', queryset=None, required=False, empty_label='Tous'
    )
    du = DateFrancaiseField(label='Expire à partir du', required=False)
    au = DateFrancaiseField(label="Expire jusqu'au", required=False)
    archives = forms.BooleanField(label='Inclure les dossiers archivés', required=False)

    def __init__(self, *args, utilisateur=None, **kwargs):
        super().__init__(*args, **kwargs)
        from comptes.models import Utilisateur

        self.fields['projet'].queryset = permissions.projets_visibles(utilisateur)
        self.fields['type'].choices = [('', 'Tous')] + list(Dossier.Type.choices)
        self.fields['statut'].choices = [('', 'Tous')] + [
            (statut, LIBELLES[statut]) for statut in ORDRE_AFFICHAGE
        ]
        self.fields['responsable'].queryset = Utilisateur.objects.filter(
            dossiers_responsable__projet__in=permissions.projets_visibles(utilisateur)
        ).distinct()

    def clean(self):
        donnees = super().clean()
        du, au = donnees.get('du'), donnees.get('au')
        if du and au and au < du:
            self.add_error('au', "La date de fin doit être postérieure à la date de début.")
        return donnees
