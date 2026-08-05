"""
Processeurs de contexte : valeurs disponibles dans tous les gabarits.
"""

from comptes.models import Utilisateur


def offres_a_rattacher(request):
    """
    Nombre d'offres publiées sur le site et pas encore rattachées.

    Affiché en pastille dans la navigation : sans ce rappel permanent, l'écran
    des offres détectées ne serait consulté que par ceux qui y pensent — ce qui
    reproduirait le défaut que la synchronisation cherche à corriger.

    S'exécutant à chaque page, la requête est évitée dès que possible : elle ne
    concerne que les comptes autorisés à créer des dossiers.
    """
    utilisateur = getattr(request, 'user', None)
    if (
        utilisateur is None
        or not utilisateur.is_authenticated
        or utilisateur.role == Utilisateur.Role.LECTEUR
    ):
        return {}

    from suivi.models import OffreDetectee

    return {
        'offres_a_rattacher': OffreDetectee.objects.filter(
            etat=OffreDetectee.Etat.NOUVELLE
        ).count()
    }
