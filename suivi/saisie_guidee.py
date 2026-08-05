"""
Saisie guidée d'un dossier, pas à pas (§7.1).

Le formulaire complet reste disponible pour qui connaît l'outil ; ce parcours
s'adresse à la création rapide et occasionnelle, où l'écran unique intimide et
où l'on ne sait pas toujours quels champs sont indispensables.

Principe de sûreté : chaque étape ne valide que ses propres champs, mais **la
validation finale rejoue le formulaire complet**. Les contrôles croisés de §7.1
(expiration postérieure à la publication, référence unique par projet, dates non
aberrantes) s'appliquent donc intégralement, même si l'utilisateur revient en
arrière ou manipule les données de session.

Aucune dépendance supplémentaire : les valeurs partielles transitent par la
session, sous forme de chaînes, jusqu'à la création effective.
"""

from django import forms

from suivi.models import Dossier

CLE_SESSION = 'saisie_guidee_dossier'


class EtapeProjetForm(forms.Form):
    """Étape 1 — à quel projet et à quel type de dossier a-t-on affaire."""

    projet = forms.ModelChoiceField(
        queryset=None, label='Projet', empty_label='— choisir —',
        help_text='Seuls les projets qui vous sont attribués sont proposés.',
    )
    type = forms.ChoiceField(label='Type de dossier', choices=Dossier.Type.choices)

    def __init__(self, *args, utilisateur=None, **kwargs):
        super().__init__(*args, **kwargs)
        from comptes import permissions

        self.fields['projet'].queryset = permissions.projets_visibles(utilisateur).filter(
            actif=True
        )


class EtapeIdentificationForm(forms.Form):
    """Étape 2 — comment le dossier se nomme et se retrouve."""

    reference = forms.CharField(
        label='Référence', max_length=100,
        help_text='Référence officielle de l’avis, par exemple AON/FSRDC/2026/012. '
                  'Elle doit être unique au sein du projet.',
    )
    intitule = forms.CharField(
        label='Intitulé', max_length=255,
        help_text='Objet de l’avis, tel qu’il est publié.',
    )


class EtapeDatesForm(forms.Form):
    """Étape 3 — les deux dates qui déterminent les alertes."""

    date_publication = forms.DateField(
        label='Date de publication', required=False,
        input_formats=['%Y-%m-%d', '%d/%m/%Y'],
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        help_text='Date à laquelle l’avis a été publié.',
    )
    date_expiration = forms.DateField(
        label='Date d’expiration', required=False,
        input_formats=['%Y-%m-%d', '%d/%m/%Y'],
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        help_text='Date limite de dépôt des offres. Sans elle, le dossier restera '
                  '« à compléter » et ne déclenchera aucune alerte d’échéance.',
    )


class EtapeSuiviForm(forms.Form):
    """Étape 4 — qui suit le dossier, et ce qu'il faut en retenir."""

    responsable = forms.ModelChoiceField(
        queryset=None, label='Responsable assigné', required=False,
        empty_label='Non assigné',
        help_text='C’est cette personne qui recevra les alertes du dossier. '
                  'Sans responsable, elles partent aux destinataires par défaut.',
    )
    observations = forms.CharField(
        label='Observations', required=False,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from comptes.models import Utilisateur

        self.fields['responsable'].queryset = Utilisateur.objects.filter(is_active=True)


# Ordre du parcours. Le libellé sert au fil d'Ariane affiché en haut de page.
ETAPES = [
    ('projet', 'Projet', EtapeProjetForm),
    ('identification', 'Identification', EtapeIdentificationForm),
    ('dates', 'Dates', EtapeDatesForm),
    ('suivi', 'Suivi', EtapeSuiviForm),
]

NOMS_ETAPES = [nom for nom, _, _ in ETAPES]


def formulaire_de_letape(nom):
    for cle, _, classe in ETAPES:
        if cle == nom:
            return classe
    return None


def numero_de_letape(nom):
    return NOMS_ETAPES.index(nom) + 1


def etape_suivante(nom):
    index = NOMS_ETAPES.index(nom)
    return NOMS_ETAPES[index + 1] if index + 1 < len(NOMS_ETAPES) else None


def etape_precedente(nom):
    index = NOMS_ETAPES.index(nom)
    return NOMS_ETAPES[index - 1] if index > 0 else None


def serialiser(donnees):
    """
    Convertit les données validées en valeurs stockables en session.

    Les objets Django (projet, responsable) sont réduits à leur identifiant et
    les dates à leur forme ISO : la session doit rester du JSON simple.
    """
    valeurs = {}
    for champ, valeur in donnees.items():
        if valeur is None or valeur == '':
            continue
        if hasattr(valeur, 'pk'):
            valeurs[champ] = valeur.pk
        elif hasattr(valeur, 'isoformat'):
            valeurs[champ] = valeur.isoformat()
        else:
            valeurs[champ] = valeur
    return valeurs


def progression(session):
    """Étapes déjà renseignées, pour le fil d'Ariane et la reprise du parcours."""
    accumulees = session.get(CLE_SESSION, {})
    return {
        nom: bool(accumulees.get(f'__{nom}__'))
        for nom in NOMS_ETAPES
    }


def etape_accessible(session, nom):
    """
    Une étape n'est atteignable que si toutes celles qui la précèdent le sont.

    Empêche d'arriver directement à la dernière étape par l'URL avec une session
    vide, ce qui produirait un formulaire final incomplet et un message d'erreur
    incompréhensible.
    """
    faites = progression(session)
    for precedente in NOMS_ETAPES[: NOMS_ETAPES.index(nom)]:
        if not faites[precedente]:
            return False
    return True


def enregistrer_etape(session, nom, donnees):
    accumulees = session.get(CLE_SESSION, {})
    accumulees.update(serialiser(donnees))
    accumulees[f'__{nom}__'] = True
    session[CLE_SESSION] = accumulees
    session.modified = True


def donnees_accumulees(session):
    """Valeurs saisies jusqu'ici, sans les marqueurs d'étape."""
    return {
        champ: valeur
        for champ, valeur in session.get(CLE_SESSION, {}).items()
        if not champ.startswith('__')
    }


def effacer(session):
    session.pop(CLE_SESSION, None)
    session.modified = True
