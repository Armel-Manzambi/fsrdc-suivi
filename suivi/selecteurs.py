"""
Construction des jeux de dossiers filtrés, et décoration par le statut calculé.

Isolé des vues pour être réutilisé tel quel par le tableau de bord (étape 4),
les exports (étape 6) et les notifications (étape 5) — la spec impose que le
calcul de statut soit partagé, pas réécrit à chaque écran (§5).
"""

from django.db.models import F, Q
from django.utils import timezone

from comptes import permissions
from suivi.statuts import ResolveurDelais, calculer_statut

# Colonnes sur lesquelles le tri est autorisé. Liste blanche : le paramètre
# vient de l'URL et ne doit pas permettre de trier sur un champ arbitraire.
TRIS_AUTORISES = {
    'reference': 'reference',
    'intitule': 'intitule',
    'projet': 'projet__code',
    'expiration': 'date_expiration',
    'publication': 'date_publication',
    'creation': 'date_creation',
}
TRI_PAR_DEFAUT = '-creation'


def appliquer_filtres(dossiers, filtres):
    """
    Applique en base tous les filtres qui s'expriment en SQL.

    `filtres` est le `cleaned_data` d'un FiltreDossiersForm valide.
    Le filtre par statut n'est pas traité ici : voir `filtrer_par_statut`.
    """
    recherche = filtres.get('recherche')
    if recherche:
        dossiers = dossiers.filter(
            Q(intitule__icontains=recherche)
            | Q(reference__icontains=recherche)
            | Q(observations__icontains=recherche)
        )

    if filtres.get('projet'):
        dossiers = dossiers.filter(projet=filtres['projet'])
    if filtres.get('type'):
        dossiers = dossiers.filter(type=filtres['type'])
    if filtres.get('responsable'):
        dossiers = dossiers.filter(responsable=filtres['responsable'])
    if filtres.get('du'):
        dossiers = dossiers.filter(date_expiration__gte=filtres['du'])
    if filtres.get('au'):
        dossiers = dossiers.filter(date_expiration__lte=filtres['au'])

    return dossiers


def appliquer_tri(dossiers, tri):
    """Tri sur liste blanche ; toute valeur inconnue retombe sur le défaut."""
    cle = tri or TRI_PAR_DEFAUT
    descendant = cle.startswith('-')
    champ = TRIS_AUTORISES.get(cle.lstrip('-'))

    if champ is None:
        champ, descendant = 'date_creation', True

    # `nulls_last` place les dates absentes en fin de liste dans les deux sens :
    # un dossier sans date d'expiration n'est pas l'échéance la plus proche.
    expression = F(champ).desc(nulls_last=True) if descendant else F(champ).asc(nulls_last=True)
    return dossiers.order_by(expression, 'reference')


def decorer_statuts(dossiers, aujourdhui=None, resolveur=None):
    """
    Attache `statut`, `statut_libelle` et `statut_classe` à chaque dossier.

    Renvoie une liste : le statut n'existant pas en base, il ne peut pas être
    porté par un QuerySet paresseux.
    """
    from suivi.statuts import CLASSES_CSS, LIBELLES

    aujourdhui = aujourdhui or timezone.localdate()
    resolveur = resolveur or ResolveurDelais()

    decores = []
    for dossier in dossiers:
        soumission = dossier.soumission_courante
        statut = calculer_statut(dossier, soumission, aujourdhui, resolveur.pour_dossier(dossier))
        dossier.statut = statut
        dossier.statut_libelle = LIBELLES[statut]
        dossier.statut_classe = CLASSES_CSS[statut]
        dossier.soumission = soumission
        decores.append(dossier)
    return decores


def filtrer_par_statut(dossiers, statut, aujourdhui=None):
    """
    Restreint un QuerySet aux dossiers ayant le statut demandé.

    Le statut est dérivé des dates et des délais propres à chaque projet (§5,
    §6) : il n'existe pas en base et ne peut donc pas être filtré en SQL sans
    réimplémenter toute la règle en expressions ORM — au risque que les deux
    implémentations divergent, ce que §5 interdit explicitement.

    Le calcul est donc fait en Python, puis converti en filtre sur les
    identifiants pour que la pagination et le tri restent gérés par la base.
    Coût : une lecture des dossiers correspondant aux autres filtres. À
    l'échelle du Fonds (quelques milliers de dossiers au plus) c'est sans
    conséquence ; au-delà, il faudrait matérialiser le statut, avec le risque
    de désynchronisation que cela implique. Voir DECISIONS.md.
    """
    if not statut:
        return dossiers

    aujourdhui = aujourdhui or timezone.localdate()
    resolveur = ResolveurDelais()

    # `select_related(None)` annule les jointures posées en amont : elles sont
    # inutiles ici puisque le calcul ne lit que des dates, `projet_id` et les
    # soumissions, préchargées en une requête supplémentaire.
    balayage = dossiers.select_related(None).prefetch_related('soumissions')
    identifiants = [
        dossier.pk
        for dossier in balayage
        if calculer_statut(
            dossier, dossier.soumission_courante, aujourdhui, resolveur.pour_dossier(dossier)
        ) == statut
    ]
    return dossiers.filter(pk__in=identifiants)


def dossiers_filtres(utilisateur, filtres, tri=None):
    """Point d'entrée unique de la liste : portée, filtres, statut, tri."""
    dossiers = permissions.dossiers_visibles(
        utilisateur, inclure_archives=bool(filtres.get('archives'))
    ).select_related('projet', 'responsable').prefetch_related('soumissions')

    dossiers = appliquer_filtres(dossiers, filtres)
    dossiers = filtrer_par_statut(dossiers, filtres.get('statut'))
    return appliquer_tri(dossiers, tri)
