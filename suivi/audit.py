"""
Journal d'audit (§7.2.3) et verrouillage optimiste (§7.2.2).

Le journal est écrit par le code applicatif et non par un signal `post_save` :
un signal ne connaît ni l'utilisateur à l'origine du changement ni la nature
métier de l'action (transmission, relance, archivage). Le prix à payer est
qu'il faut appeler explicitement `enregistrer_modification()` — les tests
vérifient que les vues le font.
"""

from django.utils import timezone

from suivi.models import EvenementDossier

# Champs suivis dans le journal. Volontairement limité aux données métier :
# ni les horodatages techniques ni le compteur de version n'ont d'intérêt pour
# un auditeur, et les inclure noierait les changements réels.
CHAMPS_SUIVIS = [
    'projet',
    'type',
    'intitule',
    'reference',
    'date_publication',
    'date_expiration',
    'date_fin_evaluation',
    'responsable',
    'observations',
]

LIBELLES_CHAMPS = {
    'projet': 'Projet',
    'type': 'Type',
    'intitule': 'Intitulé',
    'reference': 'Référence',
    'date_publication': 'Date de publication',
    'date_expiration': "Date d'expiration",
    'date_fin_evaluation': "Date de fin d'évaluation",
    'responsable': 'Responsable',
    'observations': 'Observations',
    # Champs de soumission, journalisés par les actions du cycle bailleur.
    'numero': 'Numéro de soumission',
    'date_envoi': "Date d'envoi au bailleur",
    'date_reaction': 'Date de réaction du bailleur',
    'issue': 'Issue',
    'motif_rejet': 'Motif du rejet',
    # Champs de pièce jointe.
    'nom_fichier': 'Fichier',
    'taille': 'Taille',
    'type_mime': 'Type',
}


class ModificationConcurrente(Exception):
    """
    Levée quand le dossier a été modifié par quelqu'un d'autre depuis
    l'affichage du formulaire (§7.2.2). Jamais d'écrasement silencieux.
    """


def instantane(dossier):
    """
    Photographie des champs suivis, sérialisable en JSON.

    Les clés étrangères sont enregistrées sous forme lisible (code projet, nom
    du responsable) : un journal d'audit doit rester compréhensible même si
    l'objet lié est modifié ou renommé plus tard.
    """
    valeurs = {}
    for champ in CHAMPS_SUIVIS:
        valeur = getattr(dossier, champ, None)
        if champ == 'projet':
            valeur = dossier.projet.code if dossier.projet_id else None
        elif champ == 'responsable':
            valeur = dossier.responsable.nom_complet if dossier.responsable_id else None
        elif hasattr(valeur, 'isoformat'):
            valeur = valeur.isoformat()
        valeurs[champ] = valeur
    return valeurs


def differences(avant, apres):
    """Champs réellement modifiés, sous forme {champ: (avant, après)}."""
    return {
        champ: (avant.get(champ), apres.get(champ))
        for champ in CHAMPS_SUIVIS
        if avant.get(champ) != apres.get(champ)
    }


def enregistrer_creation(dossier, utilisateur):
    return EvenementDossier.objects.create(
        dossier=dossier,
        utilisateur=utilisateur,
        type_evenement=EvenementDossier.TypeEvenement.CREATION,
        valeurs_avant=None,
        valeurs_apres=instantane(dossier),
    )


def enregistrer_transmission(soumission, utilisateur):
    """Envoi (ou renvoi) du dossier au bailleur."""
    return EvenementDossier.objects.create(
        dossier=soumission.dossier,
        utilisateur=utilisateur,
        type_evenement=(
            EvenementDossier.TypeEvenement.RESOUMISSION
            if soumission.numero > 1
            else EvenementDossier.TypeEvenement.TRANSMISSION
        ),
        valeurs_avant=None,
        valeurs_apres={
            'numero': soumission.numero,
            'date_envoi': soumission.date_envoi.isoformat(),
        },
    )


def enregistrer_reaction_bailleur(soumission, utilisateur):
    return EvenementDossier.objects.create(
        dossier=soumission.dossier,
        utilisateur=utilisateur,
        type_evenement=EvenementDossier.TypeEvenement.REACTION_BAILLEUR,
        valeurs_avant=None,
        valeurs_apres={
            'numero': soumission.numero,
            'date_reaction': soumission.date_reaction.isoformat(),
            'issue': soumission.get_issue_display() if soumission.issue else None,
            'motif_rejet': soumission.motif_rejet,
        },
    )


def enregistrer_modification(dossier, utilisateur, avant):
    """
    Journalise une modification. Ne crée aucun événement si rien n'a changé,
    pour ne pas polluer l'historique avec des enregistrements sans effet.
    """
    apres = instantane(dossier)
    ecarts = differences(avant, apres)
    if not ecarts:
        return None

    return EvenementDossier.objects.create(
        dossier=dossier,
        utilisateur=utilisateur,
        type_evenement=EvenementDossier.TypeEvenement.MODIFICATION,
        valeurs_avant={champ: valeurs[0] for champ, valeurs in ecarts.items()},
        valeurs_apres={champ: valeurs[1] for champ, valeurs in ecarts.items()},
    )


def enregistrer_archivage(dossier, utilisateur, motif):
    return EvenementDossier.objects.create(
        dossier=dossier,
        utilisateur=utilisateur,
        type_evenement=EvenementDossier.TypeEvenement.ARCHIVAGE,
        valeurs_avant={'est_archive': False},
        valeurs_apres={'est_archive': True, 'motif_archivage': motif},
    )


def enregistrer_desarchivage(dossier, utilisateur):
    return EvenementDossier.objects.create(
        dossier=dossier,
        utilisateur=utilisateur,
        type_evenement=EvenementDossier.TypeEvenement.DESARCHIVAGE,
        valeurs_avant={'est_archive': True},
        valeurs_apres={'est_archive': False},
    )


def _formater_valeur(valeur):
    """Rend une valeur du journal lisible : dates en jj/mm/aaaa, vides explicites."""
    if valeur in (None, ''):
        return '—'
    if isinstance(valeur, bool):
        return 'Oui' if valeur else 'Non'
    if isinstance(valeur, str) and len(valeur) == 10 and valeur[4] == '-' and valeur[7] == '-':
        annee, mois, jour = valeur.split('-')
        return f'{jour}/{mois}/{annee}'
    return valeur


def decrire_changements(evenement):
    """
    Traduit les JSON avant/après d'un événement en lignes affichables.

    Fait ici plutôt que dans le gabarit : apparier deux dictionnaires n'est pas
    exprimable proprement dans le langage de template Django.
    """
    avant = evenement.valeurs_avant or {}
    apres = evenement.valeurs_apres or {}

    champs = [c for c in CHAMPS_SUIVIS if c in avant or c in apres]
    champs += [c for c in apres if c not in champs and c not in CHAMPS_SUIVIS]

    return [
        {
            'libelle': LIBELLES_CHAMPS.get(champ, champ.replace('_', ' ').capitalize()),
            'avant': _formater_valeur(avant.get(champ)),
            'apres': _formater_valeur(apres.get(champ)),
            'a_un_avant': champ in avant,
        }
        for champ in champs
    ]


def enregistrer_piece_jointe(piece, utilisateur, ajoutee):
    """Dépôt ou retrait d'une pièce jointe (§7.2.3)."""
    details = {
        'nom_fichier': piece.nom_fichier,
        'taille': f'{piece.taille / 1024:.0f} Ko',
        'type_mime': piece.type_mime,
    }
    return EvenementDossier.objects.create(
        dossier=piece.dossier,
        utilisateur=utilisateur,
        type_evenement=(
            EvenementDossier.TypeEvenement.PIECE_JOINTE_AJOUTEE
            if ajoutee
            else EvenementDossier.TypeEvenement.PIECE_JOINTE_SUPPRIMEE
        ),
        valeurs_avant=details if not ajoutee else None,
        valeurs_apres=details if ajoutee else None,
    )


def enregistrer_relance(relance):
    return EvenementDossier.objects.create(
        dossier=relance.dossier,
        utilisateur=relance.auteur,
        type_evenement=EvenementDossier.TypeEvenement.RELANCE,
        valeurs_avant=None,
        valeurs_apres={
            'date': relance.date.isoformat(),
            'canal': relance.get_canal_display(),
            'commentaire': relance.commentaire,
        },
    )


def sauvegarder_avec_verrou(dossier, version_attendue):
    """
    Enregistre le dossier si personne ne l'a modifié entre-temps (§7.2.2).

    L'incrément de version est fait par une écriture conditionnelle en base :
    `UPDATE ... WHERE version = version_attendue`. Deux enregistrements
    simultanés ne peuvent donc pas réussir tous les deux, même si les deux
    requêtes arrivent en parallèle — une comparaison en Python laisserait
    passer cette situation.
    """
    from suivi.models import Dossier

    champs = {
        champ: getattr(dossier, champ)
        for champ in CHAMPS_SUIVIS
        if champ not in ('projet', 'responsable')
    }
    champs['projet_id'] = dossier.projet_id
    champs['responsable_id'] = dossier.responsable_id
    champs['version'] = version_attendue + 1
    champs['date_modification'] = timezone.now()

    lignes = Dossier.objects.filter(pk=dossier.pk, version=version_attendue).update(**champs)
    if lignes == 0:
        raise ModificationConcurrente(
            "Ce dossier a été modifié par un autre utilisateur pendant votre saisie. "
            "Vos modifications n'ont pas été enregistrées afin de ne pas écraser les "
            "siennes. Rechargez la page pour voir la version à jour, puis ressaisissez "
            "vos changements."
        )

    dossier.version = version_attendue + 1
    return dossier
