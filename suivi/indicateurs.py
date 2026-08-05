"""
Indicateurs du tableau de bord (§7.1, §7.2.6).

Reprend les mesures du classeur Excel en service, y compris celles qui
découlent du cycle de resoumission (dossiers rejetés au moins une fois,
nombre moyen de soumissions) — absentes de la spécification écrite.

Tous les calculs partent d'un jeu de dossiers **déjà restreint à la portée de
l'utilisateur** : cette fonction ne décide jamais de ce qui est visible.
"""

from dataclasses import dataclass, field

from django.utils import timezone

from suivi.models import Dossier
from suivi.statuts import (
    CLASSES_CSS,
    LIBELLES,
    ORDRE_AFFICHAGE,
    STATUTS_ALERTE,
    ResolveurDelais,
    calculer_statut,
)


@dataclass
class LigneProjet:
    code: str
    libelle: str
    dossiers: int = 0
    en_alerte: int = 0
    rejets: int = 0
    valides: int = 0


@dataclass
class Indicateurs:
    total: int = 0
    en_alerte: int = 0
    repartition: list = field(default_factory=list)
    par_projet: list = field(default_factory=list)
    delai_moyen_evaluation: float = None
    delai_moyen_reaction: float = None
    taux_validation: float = None
    dossiers_avec_rejet: int = 0
    soumissions_moyennes: float = None


def _moyenne(valeurs):
    return round(sum(valeurs) / len(valeurs), 1) if valeurs else None


def calculer_indicateurs(dossiers, aujourdhui=None):
    """
    Calcule tous les indicateurs en un seul parcours.

    `dossiers` doit être un QuerySet avec `select_related('projet')` et
    `prefetch_related('soumissions')` : sans cela, chaque dossier déclenche
    des requêtes supplémentaires.
    """
    aujourdhui = aujourdhui or timezone.localdate()
    resolveur = ResolveurDelais()

    compteurs = {statut: 0 for statut in ORDRE_AFFICHAGE}
    projets = {}

    delais_evaluation = []
    delais_reaction = []
    nombres_soumissions = []
    dossiers_avec_rejet = 0
    valides = 0
    total = 0

    for dossier in dossiers:
        total += 1
        soumissions = sorted(dossier.soumissions.all(), key=lambda s: s.numero)
        courante = soumissions[-1] if soumissions else None

        statut = calculer_statut(dossier, courante, aujourdhui, resolveur.pour_dossier(dossier))
        compteurs[statut] += 1

        ligne = projets.setdefault(
            dossier.projet_id, LigneProjet(code=dossier.projet.code, libelle=dossier.projet.libelle)
        )
        ligne.dossiers += 1
        if statut in STATUTS_ALERTE:
            ligne.en_alerte += 1

        # Délai d'évaluation : de l'expiration de l'avis à la fin de l'évaluation.
        if dossier.date_expiration and dossier.date_fin_evaluation:
            ecart = (dossier.date_fin_evaluation - dossier.date_expiration).days
            if ecart >= 0:
                delais_evaluation.append(ecart)

        if soumissions:
            nombres_soumissions.append(len(soumissions))

            # Un délai de réaction par soumission ayant obtenu une réponse :
            # moyenner par dossier masquerait les cycles de resoumission.
            for soumission in soumissions:
                if soumission.delai_reaction is not None and soumission.delai_reaction >= 0:
                    delais_reaction.append(soumission.delai_reaction)

            rejets = sum(1 for s in soumissions if s.issue == Dossier.Issue.REJETE)
            if rejets:
                dossiers_avec_rejet += 1
                ligne.rejets += 1

            if courante.issue in (Dossier.Issue.VALIDE, Dossier.Issue.OBSERVATIONS):
                valides += 1
                ligne.valides += 1

    repartition = [
        {
            'statut': statut,
            'libelle': LIBELLES[statut],
            'classe': CLASSES_CSS[statut],
            'nombre': compteurs[statut],
            'alerte': statut in STATUTS_ALERTE,
        }
        for statut in ORDRE_AFFICHAGE
    ]

    return Indicateurs(
        total=total,
        en_alerte=sum(c['nombre'] for c in repartition if c['alerte']),
        repartition=repartition,
        par_projet=sorted(projets.values(), key=lambda p: p.code),
        delai_moyen_evaluation=_moyenne(delais_evaluation),
        delai_moyen_reaction=_moyenne(delais_reaction),
        # Taux calculé sur l'ensemble des dossiers, comme dans l'Excel : il
        # répond à « quelle part du portefeuille est validée », pas à « quelle
        # part des dossiers transmis a été acceptée ».
        taux_validation=round(100 * valides / total, 1) if total else None,
        dossiers_avec_rejet=dossiers_avec_rejet,
        soumissions_moyennes=_moyenne(nombres_soumissions),
    )
