"""
Notifications par e-mail (§7.2.1).

C'est la fonctionnalité qui lève la limite structurelle de l'Excel : une
échéance ne peut plus passer inaperçue faute d'avoir ouvert le fichier. Deux
mécanismes complémentaires :

- **le résumé quotidien**, envoyé à chaque utilisateur pour ses dossiers en
  alerte, et à l'administrateur pour une vue globale ;
- **la notification immédiate**, envoyée au responsable au passage d'un dossier
  en état d'alerte, sans attendre le résumé du lendemain.

La sélection des destinataires est isolée ici et testée séparément (§10) : une
erreur silencieuse à cet endroit reviendrait à ne prévenir personne, c'est-à-dire
à reproduire le défaut que l'application doit corriger.
"""

import datetime
import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from comptes.models import Utilisateur
from suivi.models import Dossier, Parametre
from suivi.statuts import LIBELLES, STATUTS_ALERTE, ResolveurDelais, calculer_statut

journal = logging.getLogger(__name__)


def destinataires_par_defaut():
    """
    Adresses de repli, quand un dossier en alerte n'a pas de responsable
    assigné : sans elles, l'alerte n'atteindrait personne.

    Résolution : paramètre en base, sinon variable d'environnement.
    """
    parametre = Parametre.objects.filter(
        cle=Parametre.Cle.DESTINATAIRES_DEFAUT, projet__isnull=True
    ).first()
    if parametre and parametre.valeur.strip():
        return [adresse.strip() for adresse in parametre.valeur.split(',') if adresse.strip()]

    defaut = settings.NOTIFICATIONS_ADMIN_EMAIL_DEFAUT
    return [defaut] if defaut else []


def utilisateurs_notifiables():
    """
    Comptes pouvant recevoir une notification : actifs, avec une adresse, et
    n'ayant pas désactivé les notifications dans leurs préférences (§4).
    """
    return Utilisateur.objects.filter(
        is_active=True, notifications_actives=True
    ).exclude(email='')


def administrateurs_notifiables():
    return utilisateurs_notifiables().filter(role=Utilisateur.Role.ADMIN)


def dossiers_en_alerte(dossiers=None, aujourdhui=None):
    """
    Dossiers actuellement en alerte, avec leur statut calculé.

    Renvoie une liste de (dossier, statut). Les dossiers archivés sont exclus :
    ils ne demandent plus d'action.
    """
    aujourdhui = aujourdhui or timezone.localdate()
    resolveur = ResolveurDelais()

    if dossiers is None:
        dossiers = Dossier.objects.filter(est_archive=False)

    dossiers = dossiers.select_related('projet', 'responsable').prefetch_related('soumissions')

    en_alerte = []
    for dossier in dossiers:
        statut = calculer_statut(
            dossier, dossier.soumission_courante, aujourdhui, resolveur.pour_dossier(dossier)
        )
        if statut in STATUTS_ALERTE:
            en_alerte.append((dossier, statut))
    return en_alerte


def destinataires_pour_dossier(dossier):
    """
    À qui adresser l'alerte d'un dossier donné.

    Le responsable assigné en priorité — c'est l'exigence de §2.1, « une
    personne nommément responsable ». À défaut (ou si son compte est inactif ou
    a désactivé les notifications), on retombe sur les destinataires par défaut
    plutôt que de laisser l'alerte sans destinataire.
    """
    responsable = dossier.responsable
    if (
        responsable
        and responsable.is_active
        and responsable.notifications_actives
        and responsable.email
    ):
        return [responsable.email]
    return destinataires_par_defaut()


def _repartir_par_utilisateur(alertes):
    """
    Associe à chaque utilisateur notifiable les dossiers en alerte de sa portée.

    Un utilisateur reçoit les alertes des projets qu'il peut voir : un référent
    ne doit pas découvrir dans son résumé des dossiers auxquels l'application
    lui refuse l'accès.
    """
    from comptes import permissions

    repartition = {}
    for utilisateur in utilisateurs_notifiables():
        if utilisateur.a_portee_totale():
            # ADMIN et COORDINATION reçoivent la vue globale, traitée à part
            # pour l'administrateur ; la Coordination reçoit tout aussi.
            visibles = alertes
        else:
            projets = set(
                permissions.projets_visibles(utilisateur).values_list('id', flat=True)
            )
            visibles = [(d, s) for d, s in alertes if d.projet_id in projets]

        # Un utilisateur PROJET ne reçoit que ce dont il est responsable, ou les
        # dossiers non assignés de ses projets : sans ce filtre, chaque membre
        # d'un projet recevrait les alertes de tous ses collègues.
        if utilisateur.role == Utilisateur.Role.PROJET:
            visibles = [
                (d, s) for d, s in visibles
                if d.responsable_id in (utilisateur.pk, None)
            ]

        if visibles:
            repartition[utilisateur] = visibles
    return repartition


def _envoyer(sujet, gabarit, contexte, destinataires, connexion=None):
    """Envoie un message texte. Les e-mails restent en texte brut (§8)."""
    if not destinataires:
        return 0
    corps = render_to_string(gabarit, contexte)
    message = EmailMessage(
        subject=sujet,
        body=corps,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=destinataires,
        connection=connexion,
    )
    message.send(fail_silently=False)
    return 1


def envoyer_resume_quotidien(aujourdhui=None, connexion=None):
    """
    Résumé quotidien : un message par utilisateur concerné, plus une vue globale
    à l'administrateur. Renvoie le nombre de messages envoyés.
    """
    aujourdhui = aujourdhui or timezone.localdate()
    alertes = dossiers_en_alerte(aujourdhui=aujourdhui)
    connexion = connexion or get_connection()
    envoyes = 0

    for utilisateur, dossiers in _repartir_par_utilisateur(alertes).items():
        nombre = len(dossiers)
        envoyes += _envoyer(
            sujet=(
                f'[FSRDC] {nombre} dossier demande une action'
                if nombre == 1
                else f'[FSRDC] {nombre} dossiers demandent une action'
            ),
            gabarit='suivi/courriels/resume_quotidien.txt',
            contexte={
                'utilisateur': utilisateur,
                'lignes': _lignes(dossiers),
                'aujourdhui': aujourdhui,
            },
            destinataires=[utilisateur.email],
            connexion=connexion,
        )

    # Vue globale : tous les dossiers en alerte, y compris ceux sans responsable,
    # et les offres publiées sur le site qui ne sont pas encore suivies.
    from suivi.site_public import offres_a_rattacher

    a_rattacher = list(offres_a_rattacher()[:20])

    if alertes or a_rattacher:
        adresses = list(administrateurs_notifiables().values_list('email', flat=True))
        adresses = adresses or destinataires_par_defaut()
        nombre = len(alertes)
        envoyes += _envoyer(
            sujet=(
                f'[FSRDC] Vue globale : {nombre} dossier en alerte'
                if nombre == 1
                else f'[FSRDC] Vue globale : {nombre} dossiers en alerte'
            ),
            gabarit='suivi/courriels/vue_globale.txt',
            contexte={
                'lignes': _lignes(alertes),
                'sans_responsable': _lignes([(d, s) for d, s in alertes if not d.responsable_id]),
                'a_rattacher': a_rattacher,
                'aujourdhui': aujourdhui,
            },
            destinataires=adresses,
            connexion=connexion,
        )

    return envoyes


def notifier_nouvelles_alertes(aujourdhui=None, connexion=None):
    """
    Notification immédiate au responsable, au **passage** en alerte (§7.2.1).

    Un dossier peut entrer en alerte sans qu'aucun utilisateur n'agisse — par
    le seul écoulement du temps. La transition est donc détectée en comparant
    le statut calculé au dernier statut d'alerte notifié, stocké sur le dossier.
    Sans cette mémoire, l'alerte serait renvoyée chaque jour et finirait ignorée.

    Renvoie le nombre de messages envoyés.
    """
    aujourdhui = aujourdhui or timezone.localdate()
    connexion = connexion or get_connection()
    envoyes = 0

    alertes = dossiers_en_alerte(aujourdhui=aujourdhui)
    en_alerte_maintenant = {dossier.pk for dossier, _ in alertes}

    for dossier, statut in alertes:
        if dossier.alerte_notifiee == statut:
            continue  # déjà signalé pour ce statut

        envoyes += _envoyer(
            sujet=f'[FSRDC] {LIBELLES[statut]} — {dossier.reference}',
            gabarit='suivi/courriels/alerte_immediate.txt',
            contexte={
                'dossier': dossier,
                'statut': LIBELLES[statut],
                'aujourdhui': aujourdhui,
            },
            destinataires=destinataires_pour_dossier(dossier),
            connexion=connexion,
        )
        Dossier.objects.filter(pk=dossier.pk).update(
            alerte_notifiee=statut, date_alerte_notifiee=timezone.now()
        )

    # Un dossier sorti d'alerte (traité, archivé, ou délai reconfiguré) doit
    # pouvoir déclencher une nouvelle notification s'il y retombe plus tard.
    #
    # Les dossiers archivés sont volontairement inclus dans cette remise à zéro :
    # `dossiers_en_alerte()` les exclut, donc un dossier archivé alors qu'il était
    # en alerte garderait sa mémoire indéfiniment — et son désarchivage ultérieur
    # ne préviendrait plus personne.
    Dossier.objects.filter(~Q(alerte_notifiee='')).exclude(
        pk__in=en_alerte_maintenant
    ).update(alerte_notifiee='', date_alerte_notifiee=None)

    return envoyes


def envoyer_resume_hebdomadaire(aujourdhui=None, connexion=None):
    """
    Bilan hebdomadaire consolidé pour la Coordination et l'administrateur (§7.3).

    Le résumé quotidien répond à « qu'est-ce qui bloque aujourd'hui » ; celui-ci
    répond à « comment la semaine s'est passée, et que faut-il anticiper ». Il
    s'adresse donc aux rôles à portée totale, pas aux référents de projet.
    """
    from suivi.indicateurs import calculer_indicateurs
    from suivi.models import EvenementDossier, Soumission
    from suivi.site_public import offres_a_rattacher

    aujourdhui = aujourdhui or timezone.localdate()
    connexion = connexion or get_connection()
    debut = aujourdhui - datetime.timedelta(days=7)

    destinataires = list(
        utilisateurs_notifiables()
        .filter(role__in=[Utilisateur.Role.ADMIN, Utilisateur.Role.COORDINATION])
        .values_list('email', flat=True)
    )
    if not destinataires:
        destinataires = destinataires_par_defaut()
    if not destinataires:
        return 0

    dossiers = Dossier.objects.filter(est_archive=False)
    indicateurs = calculer_indicateurs(
        dossiers.select_related('projet').prefetch_related('soumissions'), aujourdhui
    )

    alertes = dossiers_en_alerte(aujourdhui=aujourdhui)

    # Échéances de la semaine à venir : ce qui va arriver, pas ce qui est passé.
    prochaines = (
        dossiers.filter(
            date_expiration__gte=aujourdhui,
            date_expiration__lte=aujourdhui + datetime.timedelta(days=7),
        )
        .select_related('projet', 'responsable')
        .order_by('date_expiration')
    )

    contexte = {
        'debut': debut,
        'aujourdhui': aujourdhui,
        'indicateurs': indicateurs,
        'lignes_alerte': _lignes(alertes),
        'prochaines': prochaines,
        'crees': dossiers.filter(date_creation__date__gte=debut).count(),
        'transmis': Soumission.objects.filter(date_envoi__gte=debut).count(),
        'reactions': Soumission.objects.filter(date_reaction__gte=debut).count(),
        'evenements': EvenementDossier.objects.filter(horodatage__date__gte=debut).count(),
        'a_rattacher': offres_a_rattacher().count(),
    }

    return _envoyer(
        sujet=f'[FSRDC] Bilan hebdomadaire au {aujourdhui:%d/%m/%Y}',
        gabarit='suivi/courriels/resume_hebdomadaire.txt',
        contexte=contexte,
        destinataires=destinataires,
        connexion=connexion,
    )


def jalons_de_rappel(projet_id=None):
    """
    Jalons de rappel avant expiration, en jours (§7.3).

    Résolution identique aux délais : valeur du projet si définie, sinon
    globale, sinon la configuration. Une liste vide désactive les rappels.
    """
    parametre = (
        Parametre.objects.filter(
            cle=Parametre.Cle.RAPPELS_AVANT_EXPIRATION, projet_id=projet_id
        ).first()
        if projet_id
        else None
    )
    if parametre is None:
        parametre = Parametre.objects.filter(
            cle=Parametre.Cle.RAPPELS_AVANT_EXPIRATION, projet__isnull=True
        ).first()

    brut = parametre.valeur if parametre else settings.RAPPELS_AVANT_EXPIRATION_DEFAUT

    jalons = set()
    for morceau in str(brut).split(','):
        morceau = morceau.strip()
        if not morceau:
            continue
        try:
            jour = int(morceau)
        except ValueError:
            # Une saisie erronée ne doit pas empêcher les autres rappels.
            journal.warning('Jalon de rappel illisible ignoré : %r', morceau)
            continue
        if jour > 0:
            jalons.add(jour)
    # Du plus lointain au plus proche : si plusieurs jalons tombent le même
    # jour, c'est le plus urgent qui doit être retenu.
    return sorted(jalons, reverse=True)


def envoyer_rappels_avant_expiration(aujourdhui=None, connexion=None):
    """
    Rappels en amont de l'expiration (§7.3), aux jalons configurés.

    Complète les alertes de §5, qui ne se déclenchent qu'une fois l'échéance
    dépassée. Un rappel n'est envoyé qu'une fois par jalon et par dossier ;
    il se réarme si la date d'expiration est repoussée.
    """
    from suivi.models import RappelEnvoye

    aujourdhui = aujourdhui or timezone.localdate()
    connexion = connexion or get_connection()
    envoyes = 0

    dossiers = (
        Dossier.objects.filter(est_archive=False, date_expiration__gte=aujourdhui)
        .select_related('projet', 'responsable')
        .prefetch_related('soumissions', 'rappels')
    )

    for dossier in dossiers:
        # Un dossier déjà transmis au bailleur n'a plus d'échéance de dépôt :
        # rappeler son expiration n'aurait aucun sens.
        if dossier.soumission_courante is not None:
            continue

        restants = (dossier.date_expiration - aujourdhui).days
        deja_faits = {r.jours_avant: r for r in dossier.rappels.all()}

        def reste_a_faire(jalon):
            precedent = deja_faits.get(jalon)
            # Une échéance repoussée réarme le jalon : le rappel précédent
            # portait sur une autre date.
            return not (
                precedent and precedent.date_expiration_visee == dossier.date_expiration
            )

        franchis = [
            jalon
            for jalon in jalons_de_rappel(dossier.projet_id)
            if restants <= jalon and reste_a_faire(jalon)
        ]
        if not franchis:
            continue

        # Plusieurs jalons peuvent être franchis en une fois — dossier saisi
        # tardivement, ou échéance rapprochée. On n'envoie **qu'un** message,
        # celui du jalon le plus serré, et on marque tous les autres comme
        # traités : les rappeler ensuite n'aurait plus aucun sens.
        jalon_retenu = min(franchis)

        envoyes += _envoyer(
            sujet=(
                f'[FSRDC] Expire dans {restants} jour{"s" if restants > 1 else ""} — '
                f'{dossier.reference}'
                if restants > 0
                else f'[FSRDC] Expire aujourd’hui — {dossier.reference}'
            ),
            gabarit='suivi/courriels/rappel_expiration.txt',
            contexte={
                'dossier': dossier,
                'jours_restants': restants,
                'jalon': jalon_retenu,
                'aujourdhui': aujourdhui,
            },
            destinataires=destinataires_pour_dossier(dossier),
            connexion=connexion,
        )
        for jalon in franchis:
            RappelEnvoye.objects.update_or_create(
                dossier=dossier, jours_avant=jalon,
                defaults={'date_expiration_visee': dossier.date_expiration},
            )

    return envoyes


def _lignes(alertes):
    """Met les alertes en forme pour les gabarits de courriel."""
    return [
        {
            'reference': dossier.reference,
            'projet': dossier.projet.code,
            'intitule': dossier.intitule,
            'statut': LIBELLES[statut],
            'responsable': dossier.responsable.nom_complet if dossier.responsable else None,
            'expiration': dossier.date_expiration,
        }
        for dossier, statut in sorted(
            alertes, key=lambda couple: (couple[0].projet.code, couple[0].reference)
        )
    ]
