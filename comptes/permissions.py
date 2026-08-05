"""
Couche d'autorisation — portée par rôle et par projet (§3).

Règle absolue : le filtrage par projet est appliqué **dans les requêtes**,
côté serveur. Aucune vue ne doit récupérer un objet puis décider ensuite de
l'afficher ou non : elle interroge directement le jeu de données autorisé.
Les fonctions ci-dessous sont l'unique porte d'entrée pour cela.
"""

from comptes.models import Utilisateur

# Rôles autorisés à écrire (créer/modifier un dossier). LECTEUR en est exclu (§3).
ROLES_ECRITURE = {Utilisateur.Role.ADMIN, Utilisateur.Role.COORDINATION, Utilisateur.Role.PROJET}


def projets_visibles(utilisateur):
    """
    QuerySet des projets sur lesquels l'utilisateur a une visibilité.

    ADMIN et COORDINATION voient tout ; PROJET et LECTEUR sont restreints aux
    projets qui leur sont attribués via UtilisateurProjet.
    """
    from suivi.models import Projet  # import local : évite une dépendance circulaire

    if not utilisateur.is_authenticated or not utilisateur.is_active:
        return Projet.objects.none()
    if utilisateur.a_portee_totale():
        return Projet.objects.all()
    return Projet.objects.filter(utilisateurs_attribues__utilisateur=utilisateur)


def dossiers_visibles(utilisateur, inclure_archives=False):
    """
    QuerySet des dossiers consultables par l'utilisateur.

    C'est le point de départ obligatoire de toute vue portant sur les dossiers :
    liste, fiche, tableau de bord, exports et notifications.
    """
    from suivi.models import Dossier

    if not utilisateur.is_authenticated or not utilisateur.is_active:
        return Dossier.objects.none()

    dossiers = Dossier.objects.filter(projet__in=projets_visibles(utilisateur))
    if not inclure_archives:
        dossiers = dossiers.filter(est_archive=False)
    return dossiers


def peut_ecrire(utilisateur):
    """Vrai si le rôle autorise l'écriture, indépendamment du projet visé."""
    return (
        utilisateur.is_authenticated
        and utilisateur.is_active
        and utilisateur.role in ROLES_ECRITURE
    )


def peut_ecrire_sur(utilisateur, projet):
    """Vrai si l'utilisateur peut créer ou modifier un dossier de ce projet."""
    return peut_ecrire(utilisateur) and projets_visibles(utilisateur).filter(pk=projet.pk).exists()


def peut_modifier_dossier(utilisateur, dossier):
    """Un dossier archivé n'est plus modifiable : il faut d'abord le désarchiver."""
    return not dossier.est_archive and peut_ecrire_sur(utilisateur, dossier.projet)


def peut_archiver(utilisateur, dossier):
    """L'archivage remplace la suppression (§7.1) et suit les mêmes droits d'écriture."""
    return peut_ecrire_sur(utilisateur, dossier.projet)


def peut_gerer_comptes(utilisateur):
    """Gestion des comptes, des rôles et des paramètres : réservée à ADMIN (§3)."""
    return (
        utilisateur.is_authenticated
        and utilisateur.is_active
        and utilisateur.role == Utilisateur.Role.ADMIN
    )


def peut_gerer_projets(utilisateur):
    """Création et modification des projets : réservée à ADMIN (§3, §7.1)."""
    return peut_gerer_comptes(utilisateur)
