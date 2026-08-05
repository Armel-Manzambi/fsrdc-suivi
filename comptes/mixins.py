"""
Mixins d'autorisation pour les vues basées sur des classes.

Ils traduisent les fonctions de comptes.permissions en garde-fous appliqués
avant l'exécution de la vue — y compris lors d'un accès direct par URL.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied

from comptes import permissions


class ConnexionRequiseMixin(LoginRequiredMixin):
    """Base commune : redirige vers la page de connexion si non authentifié."""


class AdministrateurRequisMixin(ConnexionRequiseMixin):
    """Réserve la vue au rôle ADMIN (gestion des comptes, projets, paramètres)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not permissions.peut_gerer_comptes(request.user):
            raise PermissionDenied(
                "Cette page est réservée à l'administrateur de l'application."
            )
        return super().dispatch(request, *args, **kwargs)


class EcritureRequiseMixin(ConnexionRequiseMixin):
    """Réserve la vue aux rôles autorisés à écrire (exclut LECTEUR)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not permissions.peut_ecrire(request.user):
            raise PermissionDenied(
                "Votre compte est en lecture seule : vous ne pouvez pas effectuer "
                "cette modification."
            )
        return super().dispatch(request, *args, **kwargs)


class PorteeDossiersMixin(ConnexionRequiseMixin):
    """
    Restreint le queryset d'une vue de dossiers à la portée de l'utilisateur.

    Un dossier hors portée devient introuvable (404), pas « interdit » (403) :
    l'existence même des dossiers des autres projets n'est pas révélée.
    """

    inclure_archives = False

    def get_queryset(self):
        return permissions.dossiers_visibles(
            self.request.user, inclure_archives=self.inclure_archives
        )
