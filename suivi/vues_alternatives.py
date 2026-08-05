"""
Vues alternatives sur le même jeu de dossiers (§7.3) : calendrier des échéances
et tableau par colonnes de statut.

Ni l'une ni l'autre n'introduit de donnée nouvelle : elles réordonnent ce que la
liste montre déjà, pour répondre à deux questions différentes — « quand » pour
le calendrier, « où en est-on » pour les colonnes. Toutes deux partent de
`permissions.dossiers_visibles()`, comme le reste de l'application.
"""

import calendar
import datetime

MOIS_FRANCAIS = [
    'janvier', 'février', 'mars', 'avril', 'mai', 'juin',
    'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre',
]

JOURS_FRANCAIS = ['lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim']


def mois_precedent(annee, mois):
    return (annee - 1, 12) if mois == 1 else (annee, mois - 1)


def mois_suivant(annee, mois):
    return (annee + 1, 1) if mois == 12 else (annee, mois + 1)


def libelle_mois(annee, mois):
    return f'{MOIS_FRANCAIS[mois - 1]} {annee}'


def construire_calendrier(dossiers_decores, annee, mois, aujourdhui):
    """
    Grille du mois, semaines commençant le lundi.

    Chaque case porte les dossiers dont l'expiration tombe ce jour-là. Les jours
    des mois voisins sont conservés dans la grille mais marqués, pour que les
    semaines restent complètes sans laisser croire qu'il ne s'y passe rien.
    """
    par_jour = {}
    for dossier in dossiers_decores:
        if dossier.date_expiration:
            par_jour.setdefault(dossier.date_expiration, []).append(dossier)

    grille = []
    for semaine in calendar.Calendar(firstweekday=0).monthdatescalendar(annee, mois):
        cases = []
        for jour in semaine:
            cases.append({
                'date': jour,
                'dans_le_mois': jour.month == mois,
                'aujourdhui': jour == aujourdhui,
                'dossiers': par_jour.get(jour, []),
            })
        grille.append(cases)

    return grille


def periode_du_mois(annee, mois):
    """Premier et dernier jour du mois, pour borner la requête."""
    dernier = calendar.monthrange(annee, mois)[1]
    return datetime.date(annee, mois, 1), datetime.date(annee, mois, dernier)


def repartir_par_statut(dossiers_decores, ordre):
    """
    Colonnes du tableau par statut.

    Les colonnes vides sont conservées : leur absence donnerait l'impression que
    l'étape n'existe pas, alors qu'elle est simplement inoccupée.
    """
    from suivi.statuts import CLASSES_CSS, LIBELLES

    groupes = {statut: [] for statut in ordre}
    for dossier in dossiers_decores:
        groupes[dossier.statut].append(dossier)

    return [
        {
            'statut': statut,
            'libelle': LIBELLES[statut],
            'classe': CLASSES_CSS[statut],
            'dossiers': groupes[statut],
            'nombre': len(groupes[statut]),
        }
        for statut in ordre
    ]
