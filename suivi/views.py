"""
Vues de suivi des dossiers (§7.1, §7.2).

Toutes les vues partent de `comptes.permissions` pour la portée : aucune ne
construit son propre filtre par projet (§3). Un dossier hors portée renvoie
404, jamais 403.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from comptes import permissions
from suivi import audit, selecteurs
from suivi.audit import ModificationConcurrente
from suivi.forms import (
    ArchivageForm,
    DossierForm,
    FiltreDossiersForm,
    ReactionBailleurForm,
    RelanceForm,
    TransmissionForm,
)
from suivi.indicateurs import calculer_indicateurs
from suivi.models import Dossier
from suivi.statuts import ResolveurDelais, calculer_statut

DOSSIERS_PAR_PAGE = 25


def _dossier_de_la_portee(request, pk, inclure_archives=True):
    """
    Récupère un dossier **dans la portée** de l'utilisateur.

    Interroger directement le jeu autorisé plutôt que de charger puis vérifier :
    un dossier hors portée est simplement introuvable.
    """
    return get_object_or_404(
        permissions.dossiers_visibles(request.user, inclure_archives=inclure_archives), pk=pk
    )


@login_required
def tableau_de_bord(request):
    """Tableau de bord filtré par la portée de l'utilisateur connecté (§7.1)."""
    dossiers = (
        permissions.dossiers_visibles(request.user)
        .select_related('projet')
        .prefetch_related('soumissions')
    )
    indicateurs = calculer_indicateurs(dossiers)

    # Barres du graphique de répartition : proportion du statut le plus fréquent,
    # calculée ici pour éviter toute arithmétique dans le gabarit.
    maximum = max((c['nombre'] for c in indicateurs.repartition), default=0)
    for compteur in indicateurs.repartition:
        compteur['proportion'] = round(100 * compteur['nombre'] / maximum) if maximum else 0

    return render(
        request,
        'suivi/tableau_de_bord.html',
        {
            'indicateurs': indicateurs,
            'projets': permissions.projets_visibles(request.user),
            'peut_ecrire': permissions.peut_ecrire(request.user),
            'aujourdhui': timezone.localdate(),
        },
    )


@login_required
def liste_dossiers(request):
    formulaire = FiltreDossiersForm(request.GET or None, utilisateur=request.user)
    filtres = formulaire.cleaned_data if formulaire.is_valid() else {}

    dossiers = selecteurs.dossiers_filtres(request.user, filtres, tri=request.GET.get('tri'))

    pagination = Paginator(dossiers, DOSSIERS_PAR_PAGE)
    page = pagination.get_page(request.GET.get('page'))
    page.object_list = selecteurs.decorer_statuts(page.object_list)

    # Conserve les filtres dans les liens de pagination et de tri.
    parametres = request.GET.copy()
    parametres.pop('page', None)
    parametres_tri = parametres.copy()
    parametres_tri.pop('tri', None)

    contexte = {
        'formulaire': formulaire,
        'page': page,
        'total': pagination.count,
        'tri_actuel': request.GET.get('tri', selecteurs.TRI_PAR_DEFAUT),
        'parametres': parametres.urlencode(),
        'parametres_tri': parametres_tri.urlencode(),
        'peut_ecrire': permissions.peut_ecrire(request.user),
    }

    # Requête HTMX : ne renvoyer que le tableau, pas toute la page (§8, débit limité).
    if request.headers.get('HX-Request'):
        return render(request, 'suivi/partiels/tableau_dossiers.html', contexte)
    return render(request, 'suivi/liste_dossiers.html', contexte)


@login_required
def detail_dossier(request, pk):
    dossier = _dossier_de_la_portee(request, pk)

    soumission = dossier.soumission_courante
    statut = calculer_statut(
        dossier, soumission, timezone.localdate(), ResolveurDelais().pour_dossier(dossier)
    )
    from suivi.statuts import CLASSES_CSS, LIBELLES, Statut

    evenements = [
        {'evenement': evenement, 'changements': audit.decrire_changements(evenement)}
        for evenement in dossier.evenements.select_related('utilisateur')
    ]

    peut_modifier = permissions.peut_modifier_dossier(request.user, dossier)

    return render(
        request,
        'suivi/detail_dossier.html',
        {
            'dossier': dossier,
            'soumission': soumission,
            'soumissions': dossier.soumissions.select_related('auteur'),
            'statut': statut,
            'statut_libelle': LIBELLES[statut],
            'statut_classe': CLASSES_CSS[statut],
            'evenements': evenements,
            'relances': dossier.relances.select_related('auteur'),
            'peut_modifier': peut_modifier,
            'peut_archiver': permissions.peut_archiver(request.user, dossier),
            # Une transmission n'est proposée que si le dossier n'a jamais été
            # transmis, ou si la dernière soumission a été rejetée.
            'peut_transmettre': peut_modifier and (soumission is None or soumission.est_rejetee),
            'peut_enregistrer_reaction': (
                peut_modifier and soumission is not None and soumission.date_reaction is None
            ),
            'est_resoumission': soumission is not None and soumission.est_rejetee,
        },
    )


@login_required
def creer_dossier(request):
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied(
            "Votre compte est en lecture seule : vous ne pouvez pas créer de dossier."
        )

    if request.method == 'POST':
        formulaire = DossierForm(request.POST, utilisateur=request.user)
        if formulaire.is_valid():
            with transaction.atomic():
                dossier = formulaire.save(commit=False)
                dossier.auteur = request.user
                dossier.save()
                audit.enregistrer_creation(dossier, request.user)
            messages.success(request, f'Le dossier {dossier.reference} a été créé.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = DossierForm(utilisateur=request.user)

    return render(
        request,
        'suivi/formulaire_dossier.html',
        {'formulaire': formulaire, 'titre': 'Nouveau dossier'},
    )


@login_required
def modifier_dossier(request, pk):
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_modifier_dossier(request.user, dossier):
        if dossier.est_archive:
            raise PermissionDenied(
                "Ce dossier est archivé. Désarchivez-le avant de le modifier."
            )
        raise PermissionDenied(
            "Vous n'êtes pas autorisé à modifier les dossiers de ce projet."
        )

    if request.method == 'POST':
        # Version affichée à l'ouverture du formulaire, pour détecter une
        # modification concurrente (§7.2.2).
        try:
            version_affichee = int(request.POST.get('version', ''))
        except ValueError:
            version_affichee = -1

        avant = audit.instantane(dossier)
        formulaire = DossierForm(request.POST, instance=dossier, utilisateur=request.user)
        if formulaire.is_valid():
            try:
                with transaction.atomic():
                    modifie = formulaire.save(commit=False)
                    audit.sauvegarder_avec_verrou(modifie, version_affichee)
                    audit.enregistrer_modification(modifie, request.user, avant)
            except ModificationConcurrente as erreur:
                messages.error(request, str(erreur))
                return redirect('suivi:detail_dossier', pk=dossier.pk)

            messages.success(request, f'Le dossier {dossier.reference} a été modifié.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = DossierForm(instance=dossier, utilisateur=request.user)

    return render(
        request,
        'suivi/formulaire_dossier.html',
        {
            'formulaire': formulaire,
            'dossier': dossier,
            'titre': f'Modifier {dossier.reference}',
        },
    )


@login_required
def archiver_dossier(request, pk):
    """Archivage avec motif — il n'existe pas de suppression définitive (§7.1)."""
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_archiver(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à archiver ce dossier.")
    if dossier.est_archive:
        messages.info(request, 'Ce dossier est déjà archivé.')
        return redirect('suivi:detail_dossier', pk=dossier.pk)

    if request.method == 'POST':
        formulaire = ArchivageForm(request.POST)
        if formulaire.is_valid():
            with transaction.atomic():
                dossier.est_archive = True
                dossier.motif_archivage = formulaire.cleaned_data['motif']
                dossier.date_archivage = timezone.now()
                dossier.archive_par = request.user
                dossier.save(
                    update_fields=['est_archive', 'motif_archivage', 'date_archivage', 'archive_par']
                )
                audit.enregistrer_archivage(dossier, request.user, dossier.motif_archivage)
            messages.success(request, f'Le dossier {dossier.reference} a été archivé.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = ArchivageForm()

    return render(
        request, 'suivi/archiver_dossier.html', {'formulaire': formulaire, 'dossier': dossier}
    )


@login_required
def desarchiver_dossier(request, pk):
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_archiver(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à désarchiver ce dossier.")

    if request.method == 'POST' and dossier.est_archive:
        with transaction.atomic():
            dossier.est_archive = False
            dossier.motif_archivage = ''
            dossier.date_archivage = None
            dossier.archive_par = None
            dossier.save(
                update_fields=['est_archive', 'motif_archivage', 'date_archivage', 'archive_par']
            )
            audit.enregistrer_desarchivage(dossier, request.user)
        messages.success(request, f'Le dossier {dossier.reference} a été désarchivé.')

    return redirect('suivi:detail_dossier', pk=dossier.pk)


@login_required
def transmettre_au_bailleur(request, pk):
    """
    Transmission au bailleur : première soumission, ou resoumission après un
    rejet. Chaque cycle est conservé — c'est ce que l'Excel archivait en texte
    libre et que l'on rend ici exploitable.
    """
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_modifier_dossier(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à transmettre ce dossier.")

    precedente = dossier.soumission_courante
    if precedente is not None and not precedente.est_rejetee:
        messages.info(
            request,
            'Ce dossier est déjà transmis au bailleur. Une nouvelle soumission '
            "n'est possible qu'après un rejet.",
        )
        return redirect('suivi:detail_dossier', pk=dossier.pk)

    if request.method == 'POST':
        formulaire = TransmissionForm(request.POST, dossier=dossier, precedente=precedente)
        if formulaire.is_valid():
            with transaction.atomic():
                soumission = formulaire.save(commit=False)
                soumission.dossier = dossier
                soumission.auteur = request.user
                soumission.numero = (precedente.numero + 1) if precedente else 1
                soumission.save()
                audit.enregistrer_transmission(soumission, request.user)
            if soumission.numero > 1:
                messages.success(
                    request,
                    f'Resoumission n°{soumission.numero} enregistrée. Le décompte du '
                    'délai de réaction du bailleur repart de zéro.',
                )
            else:
                messages.success(request, 'La transmission au bailleur a été enregistrée.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = TransmissionForm(
            dossier=dossier, precedente=precedente, initial={'date_envoi': timezone.localdate()}
        )

    return render(
        request,
        'suivi/transmettre_au_bailleur.html',
        {
            'formulaire': formulaire,
            'dossier': dossier,
            'precedente': precedente,
            'numero': (precedente.numero + 1) if precedente else 1,
        },
    )


@login_required
def enregistrer_reaction(request, pk):
    """Saisie de la réaction du bailleur sur la soumission courante."""
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_modifier_dossier(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à modifier ce dossier.")

    soumission = dossier.soumission_courante
    if soumission is None:
        messages.info(request, "Ce dossier n'a pas encore été transmis au bailleur.")
        return redirect('suivi:detail_dossier', pk=dossier.pk)

    if request.method == 'POST':
        formulaire = ReactionBailleurForm(request.POST, instance=soumission)
        if formulaire.is_valid():
            with transaction.atomic():
                soumission = formulaire.save()
                audit.enregistrer_reaction_bailleur(soumission, request.user)
            messages.success(request, 'La réaction du bailleur a été enregistrée.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = ReactionBailleurForm(instance=soumission)

    return render(
        request,
        'suivi/enregistrer_reaction.html',
        {'formulaire': formulaire, 'dossier': dossier, 'soumission': soumission},
    )


@login_required
def ajouter_relance(request, pk):
    """Traçabilité des relances au bailleur (§7.2.5)."""
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_modifier_dossier(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à enregistrer une relance.")

    if request.method == 'POST':
        formulaire = RelanceForm(request.POST)
        if formulaire.is_valid():
            with transaction.atomic():
                relance = formulaire.save(commit=False)
                relance.dossier = dossier
                relance.auteur = request.user
                relance.save()
                audit.enregistrer_relance(relance)
            messages.success(request, 'La relance a été enregistrée.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = RelanceForm(initial={'date': timezone.localdate()})

    return render(
        request, 'suivi/ajouter_relance.html', {'formulaire': formulaire, 'dossier': dossier}
    )
