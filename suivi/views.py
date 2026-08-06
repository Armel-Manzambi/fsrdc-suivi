"""
Vues de suivi des dossiers (§7.1, §7.2).

Toutes les vues partent de `comptes.permissions` pour la portée : aucune ne
construit son propre filtre par projet (§3). Un dossier hors portée renvoie
404, jamais 403.
"""

import datetime
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from comptes import permissions
from suivi import audit, exports, saisie_guidee, selecteurs, site_public, vues_alternatives
from suivi.audit import ModificationConcurrente
from suivi.forms import (
    ArchivageForm,
    DossierForm,
    FiltreDossiersForm,
    PieceJointeForm,
    ProjetForm,
    ReactionBailleurForm,
    RelanceForm,
    TransmissionForm,
)
from suivi.indicateurs import calculer_indicateurs
from suivi.models import Dossier, OffreDetectee, PieceJointe, Projet
from suivi.statuts import ResolveurDelais, calculer_statut

DOSSIERS_PAR_PAGE = 25
# Nombre d'événements d'audit affichés sur la fiche ; au-delà, l'écran dédié.
EVENEMENTS_SUR_LA_FICHE = 10
EVENEMENTS_PAR_PAGE = 50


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


def service_worker(request):
    """
    Sert le service worker depuis la racine du site (§7.3).

    Deux contraintes se combinent ici :

    - un service worker ne s'applique qu'au dossier dont il provient. Servi
      sous `/static/`, il ne couvrirait que `/static/` et n'aurait aucun effet ;
    - son URL doit rester **stable**. C'est en comparant le contenu servi à
      cette adresse que le navigateur détecte une nouvelle version ; une URL
      versionnée créerait une inscription distincte à chaque déploiement, sans
      jamais remplacer la précédente.

    D'où un envoi direct du fichier avec `no-cache` : le reverse proxy pose
    volontiers un cache long sur `/static/`, ce qui figerait le worker.
    """
    chemin = Path(settings.BASE_DIR) / 'static' / 'js' / 'service-worker.js'
    try:
        contenu = chemin.read_text(encoding='utf-8')
    except FileNotFoundError:
        raise Http404

    reponse = HttpResponse(contenu, content_type='application/javascript; charset=utf-8')
    reponse['Cache-Control'] = 'no-cache, max-age=0'
    reponse['Service-Worker-Allowed'] = '/'
    return reponse


def tableau_public(request):
    """
    Tableau de bord public, sans compte nominatif (§7.3).

    **Désactivé par défaut** (`TABLEAU_PUBLIC_ACTIF`). Ouvrir sans
    authentification une page alimentée par des dossiers de passation de
    marchés demande une décision explicite, pas un réglage hérité.

    Ce qui y figure : uniquement des **agrégats**. Nombre de dossiers par
    statut et par projet, délais moyens, taux de validation.

    Ce qui n'y figure jamais, et pourquoi :

    - références et intitulés — ils désignent des marchés en cours et
      permettraient de suivre nominativement un dossier de l'extérieur ;
    - noms des responsables — donnée personnelle, sans objet ici ;
    - dates d'évaluation et de transmission au bailleur — calendrier interne
      dont la divulgation pourrait être exploitée par un soumissionnaire ;
    - observations et motifs de rejet — appréciations internes.

    Autrement dit : la page répond à « le portefeuille est-il tenu ? », jamais
    à « où en est tel dossier ? ».
    """
    if not settings.TABLEAU_PUBLIC_ACTIF:
        raise Http404

    dossiers = (
        Dossier.objects.filter(est_archive=False)
        .select_related('projet')
        .prefetch_related('soumissions')
    )
    indicateurs = calculer_indicateurs(dossiers)

    maximum = max((c['nombre'] for c in indicateurs.repartition), default=0)
    for compteur in indicateurs.repartition:
        compteur['proportion'] = round(100 * compteur['nombre'] / maximum) if maximum else 0

    reponse = render(
        request,
        'suivi/tableau_public.html',
        {
            'indicateurs': indicateurs,
            'aujourdhui': timezone.localdate(),
            'organisation': settings.TABLEAU_PUBLIC_ORGANISATION,
        },
    )
    # Page anonyme et purement agrégée : elle peut être mise en cache, ce qui
    # évite de recalculer les indicateurs à chaque visite extérieure.
    reponse['Cache-Control'] = f'public, max-age={settings.TABLEAU_PUBLIC_CACHE_SECONDES}'
    # Aucun contenu personnalisé : rien ne doit être indexé comme tel, mais la
    # page n'a pas non plus vocation à être masquée aux moteurs.
    reponse['X-Robots-Tag'] = 'noarchive'
    return reponse


@login_required
def calendrier_dossiers(request):
    """Calendrier mensuel des échéances (§7.3), dans la portée de l'utilisateur."""
    aujourdhui = timezone.localdate()
    try:
        annee = int(request.GET.get('annee', aujourdhui.year))
        mois = int(request.GET.get('mois', aujourdhui.month))
        if not 1 <= mois <= 12 or not 2000 <= annee <= 2100:
            raise ValueError
    except (TypeError, ValueError):
        annee, mois = aujourdhui.year, aujourdhui.month

    debut, fin = vues_alternatives.periode_du_mois(annee, mois)

    # La grille déborde sur les mois voisins : on élargit la requête d'une
    # semaine de chaque côté pour que ces cases ne paraissent pas vides à tort.
    marge = datetime.timedelta(days=7)
    dossiers = selecteurs.decorer_statuts(
        permissions.dossiers_visibles(request.user)
        .filter(date_expiration__gte=debut - marge, date_expiration__lte=fin + marge)
        .select_related('projet', 'responsable')
        .prefetch_related('soumissions')
    )

    precedent = vues_alternatives.mois_precedent(annee, mois)
    suivant = vues_alternatives.mois_suivant(annee, mois)

    return render(
        request,
        'suivi/calendrier.html',
        {
            'grille': vues_alternatives.construire_calendrier(
                dossiers, annee, mois, aujourdhui
            ),
            'jours': vues_alternatives.JOURS_FRANCAIS,
            'libelle_mois': vues_alternatives.libelle_mois(annee, mois),
            'precedent': {'annee': precedent[0], 'mois': precedent[1],
                          'libelle': vues_alternatives.libelle_mois(*precedent)},
            'suivant': {'annee': suivant[0], 'mois': suivant[1],
                        'libelle': vues_alternatives.libelle_mois(*suivant)},
            'aujourdhui': aujourdhui,
            'nombre': sum(1 for d in dossiers if debut <= d.date_expiration <= fin),
        },
    )


@login_required
def colonnes_statut(request):
    """Tableau par colonnes de statut (§7.3) — vue de pilotage du portefeuille."""
    from suivi.statuts import ORDRE_AFFICHAGE

    dossiers = selecteurs.decorer_statuts(
        permissions.dossiers_visibles(request.user)
        .select_related('projet', 'responsable')
        .prefetch_related('soumissions')
    )

    return render(
        request,
        'suivi/colonnes_statut.html',
        {
            'colonnes': vues_alternatives.repartir_par_statut(dossiers, ORDRE_AFFICHAGE),
            'total': len(dossiers),
        },
    )


def _resume_filtres(formulaire):
    """Rappelle les filtres appliqués dans le document exporté (§7.1)."""
    if not formulaire.is_valid():
        return ''
    parties = []
    for champ, valeur in formulaire.cleaned_data.items():
        if not valeur:
            continue
        libelle = formulaire.fields[champ].label
        if champ == 'statut':
            from suivi.statuts import LIBELLES

            valeur = LIBELLES.get(valeur, valeur)
        elif champ == 'type':
            valeur = dict(Dossier.Type.choices).get(valeur, valeur)
        elif champ == 'archives':
            valeur = 'oui'
        elif hasattr(valeur, 'strftime'):
            valeur = f'{valeur:%d/%m/%Y}'
        parties.append(f'{libelle} : {valeur}')
    return ' · '.join(parties)


def _reponse_fichier(contenu, nom, type_mime):
    reponse = HttpResponse(contenu, content_type=type_mime)
    reponse['Content-Disposition'] = f'attachment; filename="{nom}"'
    return reponse


@login_required
def exporter_dossiers(request, format_export):
    """
    Export de la liste **telle qu'affichée** : mêmes filtres, même portée.

    Le jeu de données vient de `dossiers_filtres`, comme la liste elle-même ;
    un export ne doit jamais révéler plus que l'écran correspondant (§3).
    """
    formulaire = FiltreDossiersForm(request.GET or None, utilisateur=request.user)
    filtres = formulaire.cleaned_data if formulaire.is_valid() else {}

    dossiers = selecteurs.decorer_statuts(
        selecteurs.dossiers_filtres(request.user, filtres, tri=request.GET.get('tri'))
    )
    resume = _resume_filtres(formulaire)

    if format_export == 'pdf':
        return _reponse_fichier(
            exports.exporter_dossiers_pdf(dossiers, resume),
            exports.nom_de_fichier('dossiers_fsrdc', 'pdf'),
            'application/pdf',
        )
    return _reponse_fichier(
        exports.exporter_dossiers_excel(dossiers, resume),
        exports.nom_de_fichier('dossiers_fsrdc', 'xlsx'),
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


@login_required
def exporter_tableau_de_bord(request, format_export):
    dossiers = (
        permissions.dossiers_visibles(request.user)
        .select_related('projet')
        .prefetch_related('soumissions')
    )
    indicateurs = calculer_indicateurs(dossiers)

    if format_export == 'pdf':
        return _reponse_fichier(
            exports.exporter_tableau_de_bord_pdf(indicateurs),
            exports.nom_de_fichier('tableau_de_bord_fsrdc', 'pdf'),
            'application/pdf',
        )
    return _reponse_fichier(
        exports.exporter_tableau_de_bord_excel(indicateurs),
        exports.nom_de_fichier('tableau_de_bord_fsrdc', 'xlsx'),
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


@login_required
def detail_dossier(request, pk):
    dossier = _dossier_de_la_portee(request, pk)

    soumission = dossier.soumission_courante
    statut = calculer_statut(
        dossier, soumission, timezone.localdate(), ResolveurDelais().pour_dossier(dossier)
    )
    from suivi.statuts import CLASSES_CSS, LIBELLES, Statut

    # Le journal n'est pas purgé : un dossier très actif en accumule des
    # centaines. La fiche n'affiche que les plus récents, le reste est
    # consultable sur un écran dédié et paginé (§8, pages légères).
    tous_les_evenements = dossier.evenements.select_related('utilisateur')
    evenements = [
        {'evenement': evenement, 'changements': audit.decrire_changements(evenement)}
        for evenement in tous_les_evenements[:EVENEMENTS_SUR_LA_FICHE]
    ]
    nombre_evenements = tous_les_evenements.count()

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
            'nombre_evenements': nombre_evenements,
            'journal_tronque': nombre_evenements > EVENEMENTS_SUR_LA_FICHE,
            'relances': dossier.relances.select_related('auteur'),
            'pieces_jointes': dossier.pieces_jointes.select_related('auteur'),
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
def journal_dossier(request, pk):
    """Journal d'audit complet d'un dossier, paginé (§7.2.3)."""
    dossier = _dossier_de_la_portee(request, pk)

    pagination = Paginator(
        dossier.evenements.select_related('utilisateur'), EVENEMENTS_PAR_PAGE
    )
    page = pagination.get_page(request.GET.get('page'))

    return render(
        request,
        'suivi/journal_dossier.html',
        {
            'dossier': dossier,
            'page': page,
            'total': pagination.count,
            'evenements': [
                {'evenement': evenement, 'changements': audit.decrire_changements(evenement)}
                for evenement in page.object_list
            ],
        },
    )


@login_required
def creer_dossier_guide(request, etape='projet'):
    """
    Création guidée pas à pas (§7.1).

    Chaque étape ne valide que ses propres champs ; la création finale rejoue le
    formulaire complet, de sorte que les contrôles croisés s'appliquent quoi
    qu'il arrive — y compris si l'utilisateur revient en arrière ou trafique la
    session.
    """
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied(
            'Votre compte est en lecture seule : vous ne pouvez pas créer de dossier.'
        )

    if etape not in saisie_guidee.NOMS_ETAPES:
        raise Http404

    if not saisie_guidee.etape_accessible(request.session, etape):
        messages.info(request, 'Reprenons depuis le début : la saisie était incomplète.')
        return redirect('suivi:creer_dossier_guide', etape='projet')

    classe = saisie_guidee.formulaire_de_letape(etape)
    arguments = {'utilisateur': request.user} if etape == 'projet' else {}

    if request.method == 'POST':
        formulaire = classe(request.POST, **arguments)
        if formulaire.is_valid():
            saisie_guidee.enregistrer_etape(request.session, etape, formulaire.cleaned_data)
            suivante = saisie_guidee.etape_suivante(etape)
            if suivante:
                return redirect('suivi:creer_dossier_guide', etape=suivante)
            return redirect('suivi:creer_dossier_guide_recapitulatif')
    else:
        formulaire = classe(
            initial=saisie_guidee.donnees_accumulees(request.session), **arguments
        )

    return render(
        request,
        'suivi/saisie_guidee.html',
        {
            'formulaire': formulaire,
            'etape': etape,
            'numero': saisie_guidee.numero_de_letape(etape),
            'total': len(saisie_guidee.ETAPES),
            'etapes': saisie_guidee.ETAPES,
            'progression': saisie_guidee.progression(request.session),
            'precedente': saisie_guidee.etape_precedente(etape),
        },
    )


@login_required
def creer_dossier_guide_recapitulatif(request):
    """
    Dernière étape : montrer ce qui va être enregistré, puis créer.

    Le formulaire complet est reconstruit à partir de la session et validé
    intégralement. Une erreur détectée ici (référence déjà prise, expiration
    antérieure à la publication) renvoie vers l'étape concernée plutôt que
    d'afficher un message sans issue.
    """
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied('Votre compte est en lecture seule.')

    donnees = saisie_guidee.donnees_accumulees(request.session)
    if not saisie_guidee.etape_accessible(request.session, saisie_guidee.NOMS_ETAPES[-1]):
        return redirect('suivi:creer_dossier_guide', etape='projet')

    formulaire = DossierForm(donnees, utilisateur=request.user)
    valide = formulaire.is_valid()

    if request.method == 'POST' and valide:
        with transaction.atomic():
            dossier = formulaire.save(commit=False)
            dossier.auteur = request.user
            dossier.save()
            audit.enregistrer_creation(dossier, request.user)
        saisie_guidee.effacer(request.session)
        messages.success(request, f'Le dossier {dossier.reference} a été créé.')
        return redirect('suivi:detail_dossier', pk=dossier.pk)

    # Rattache chaque erreur à l'étape où le champ se saisit, pour proposer un
    # retour direct plutôt qu'un message sans action possible.
    champs_par_etape = {
        nom: list(classe(utilisateur=request.user).fields if nom == 'projet' else classe().fields)
        for nom, _, classe in saisie_guidee.ETAPES
    }
    erreurs = []
    for champ, messages_erreur in formulaire.errors.items():
        etape_concernee = next(
            (nom for nom, champs in champs_par_etape.items() if champ in champs), 'projet'
        )
        erreurs.append({
            'libelle': formulaire.fields[champ].label if champ in formulaire.fields else champ,
            'messages': messages_erreur,
            'etape': etape_concernee,
        })

    return render(
        request,
        'suivi/saisie_guidee_recapitulatif.html',
        {
            'formulaire': formulaire,
            'valide': valide,
            'erreurs': erreurs,
            # Le récapitulatif doit se lire comme la fiche du dossier : le type
            # y figure sous son libellé, pas sous son code technique.
            'type_libelle': dict(Dossier.Type.choices).get(
                formulaire.cleaned_data.get('type') if hasattr(formulaire, 'cleaned_data') else None
            ),
            'etapes': saisie_guidee.ETAPES,
            'progression': saisie_guidee.progression(request.session),
            'total': len(saisie_guidee.ETAPES),
        },
    )


@login_required
def abandonner_saisie_guidee(request):
    saisie_guidee.effacer(request.session)
    messages.info(request, 'La saisie guidée a été abandonnée.')
    return redirect('suivi:liste_dossiers')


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
def liste_projets(request):
    """
    Gestion des projets sans passer par l'administration Django (§7.1).

    L'admin Django ferait techniquement l'affaire, mais il est partiellement en
    anglais, ne suit pas l'identité visuelle du Fonds, et expose la table
    `Parametre` brute — ce que §7.1 appelle une « intervention technique ».
    """
    if not permissions.peut_gerer_projets(request.user):
        raise PermissionDenied(
            'La gestion des projets est réservée à l’administrateur de l’application.'
        )

    projets = Projet.objects.annotate(
        nombre_dossiers=Count('dossiers', filter=Q(dossiers__est_archive=False))
    ).prefetch_related('parametres')

    return render(request, 'suivi/liste_projets.html', {'projets': projets})


@login_required
def creer_projet(request):
    if not permissions.peut_gerer_projets(request.user):
        raise PermissionDenied('La gestion des projets est réservée à l’administrateur.')

    if request.method == 'POST':
        formulaire = ProjetForm(request.POST)
        if formulaire.is_valid():
            with transaction.atomic():
                projet = formulaire.save()
                formulaire.enregistrer_delais(projet)
            messages.success(request, f'Le projet {projet.code} a été créé.')
            return redirect('suivi:liste_projets')
    else:
        formulaire = ProjetForm()

    return render(
        request,
        'suivi/formulaire_projet.html',
        {'formulaire': formulaire, 'titre': 'Nouveau projet'},
    )


@login_required
def modifier_projet(request, pk):
    if not permissions.peut_gerer_projets(request.user):
        raise PermissionDenied('La gestion des projets est réservée à l’administrateur.')

    projet = get_object_or_404(Projet, pk=pk)

    if request.method == 'POST':
        formulaire = ProjetForm(request.POST, instance=projet)
        if formulaire.is_valid():
            with transaction.atomic():
                projet = formulaire.save()
                formulaire.enregistrer_delais(projet)
            messages.success(request, f'Le projet {projet.code} a été modifié.')
            return redirect('suivi:liste_projets')
    else:
        formulaire = ProjetForm(instance=projet)

    return render(
        request,
        'suivi/formulaire_projet.html',
        {
            'formulaire': formulaire,
            'projet': projet,
            'titre': f'Modifier le projet {projet.code}',
            'nombre_dossiers': projet.dossiers.filter(est_archive=False).count(),
        },
    )


@login_required
def offres_detectees(request):
    """
    Offres publiées sur le site et pas encore rattachées à un dossier.

    Écran réservé aux rôles pouvant écrire : rattacher revient à créer un
    dossier. Les divergences constatées après rattachement sont listées à part.
    """
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied(
            'Le rattachement des offres publiées est réservé aux comptes '
            'autorisés à créer des dossiers.'
        )

    return render(
        request,
        'suivi/offres_detectees.html',
        {
            'offres': site_public.offres_a_rattacher(),
            'divergences': site_public.divergences_en_cours(),
            'url_site': settings.SITE_PUBLIC_URL_CARRIERES,
        },
    )


@login_required
def rattacher_offre(request, pk):
    """
    Crée un dossier à partir d'une offre détectée.

    Le formulaire est pré-rempli avec ce que le site fournit ; l'agent complète
    le projet et la référence, que le site ne connaît pas.
    """
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied('Vous ne pouvez pas créer de dossier.')

    offre = get_object_or_404(
        OffreDetectee, pk=pk, etat=OffreDetectee.Etat.NOUVELLE
    )

    if request.method == 'POST':
        formulaire = DossierForm(request.POST, utilisateur=request.user)
        if formulaire.is_valid():
            with transaction.atomic():
                dossier = formulaire.save(commit=False)
                dossier.auteur = request.user
                dossier.save()
                audit.enregistrer_creation(dossier, request.user)

                offre.etat = OffreDetectee.Etat.RATTACHEE
                offre.dossier = dossier
                offre.divergence = ''
                offre.save(update_fields=['etat', 'dossier', 'divergence'])

            messages.success(
                request,
                f'Le dossier {dossier.reference} a été créé à partir de l’offre publiée.',
            )
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        # Pré-remplissage : tout ce que le site fournit. Le projet et la
        # référence restent à saisir — ils n'existent pas côté site.
        description = offre.description.strip()
        if len(description) > 2000:
            description = description[:2000] + '…'
        observations = '\n\n'.join(filter(None, [
            f'Offre publiée sur le site le '
            f'{offre.date_publication:%d/%m/%Y}.' if offre.date_publication else '',
            f'Lieu : {offre.lieu}' if offre.lieu else '',
            description,
        ]))
        formulaire = DossierForm(
            utilisateur=request.user,
            initial={
                'type': offre.type_dossier_suggere,
                'intitule': offre.titre[:255],
                'date_publication': offre.date_publication,
                'date_expiration': offre.date_expiration,
                'observations': observations,
            },
        )

    return render(
        request,
        'suivi/rattacher_offre.html',
        {'formulaire': formulaire, 'offre': offre, 'titre': 'Rattacher une offre publiée'},
    )


@login_required
def ignorer_offre(request, pk):
    """
    Écarte une offre détectée : republication, doublon, offre d'un partenaire…

    L'offre n'est pas supprimée — elle serait redétectée au passage suivant, et
    la trace de la décision serait perdue.
    """
    if not permissions.peut_ecrire(request.user):
        raise PermissionDenied('Vous ne pouvez pas modifier les offres détectées.')

    offre = get_object_or_404(OffreDetectee, pk=pk)

    if request.method == 'POST':
        offre.etat = OffreDetectee.Etat.IGNOREE
        offre.motif_ignoree = (request.POST.get('motif') or '').strip()[:255]
        offre.save(update_fields=['etat', 'motif_ignoree'])
        messages.success(request, 'Cette offre ne sera plus proposée au rattachement.')

    return redirect('suivi:offres_detectees')


@login_required
def ajouter_piece_jointe(request, pk):
    """Dépôt d'une pièce jointe : le dossier devient autoportant (§7.2.4)."""
    dossier = _dossier_de_la_portee(request, pk)

    if not permissions.peut_modifier_dossier(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à ajouter une pièce à ce dossier.")

    if request.method == 'POST':
        formulaire = PieceJointeForm(request.POST, request.FILES)
        if formulaire.is_valid():
            with transaction.atomic():
                piece = formulaire.save(commit=False)
                piece.dossier = dossier
                piece.auteur = request.user
                piece.nom_fichier = piece.fichier.name
                piece.taille = piece.fichier.size
                piece.type_mime = getattr(formulaire.cleaned_data['fichier'], 'content_type', '') or ''
                piece.save()
                audit.enregistrer_piece_jointe(piece, request.user, ajoutee=True)
            messages.success(request, f'« {piece.nom_fichier} » a été joint au dossier.')
            return redirect('suivi:detail_dossier', pk=dossier.pk)
    else:
        formulaire = PieceJointeForm()

    return render(
        request,
        'suivi/ajouter_piece_jointe.html',
        {'formulaire': formulaire, 'dossier': dossier},
    )


@login_required
def telecharger_piece_jointe(request, pk):
    """
    Téléchargement d'une pièce jointe, **contrôlé par la portée**.

    Les fichiers ne doivent jamais être servis directement par le serveur web
    depuis MEDIA_ROOT : une URL devinée donnerait accès à un rapport
    d'évaluation sans aucune vérification. Le fichier transite donc par cette
    vue, qui part du jeu de dossiers autorisé (§3).
    """
    piece = get_object_or_404(
        PieceJointe.objects.select_related('dossier__projet').filter(
            dossier__in=permissions.dossiers_visibles(request.user, inclure_archives=True)
        ),
        pk=pk,
    )

    try:
        fichier = piece.fichier.open('rb')
    except FileNotFoundError:
        messages.error(
            request,
            f'Le fichier « {piece.nom_fichier} » est introuvable sur le serveur. '
            'Signalez-le à l’administrateur : la pièce est référencée mais absente.',
        )
        return redirect('suivi:detail_dossier', pk=piece.dossier_id)

    reponse = FileResponse(
        fichier,
        as_attachment=True,
        filename=piece.nom_fichier,
        content_type=piece.type_mime or 'application/octet-stream',
    )
    return reponse


@login_required
def supprimer_piece_jointe(request, pk):
    """Suppression d'une pièce jointe, tracée dans le journal d'audit."""
    piece = get_object_or_404(
        PieceJointe.objects.select_related('dossier__projet').filter(
            dossier__in=permissions.dossiers_visibles(request.user, inclure_archives=True)
        ),
        pk=pk,
    )
    dossier = piece.dossier

    if not permissions.peut_modifier_dossier(request.user, dossier):
        raise PermissionDenied("Vous n'êtes pas autorisé à supprimer cette pièce jointe.")

    if request.method == 'POST':
        nom = piece.nom_fichier
        with transaction.atomic():
            audit.enregistrer_piece_jointe(piece, request.user, ajoutee=False)
            # Le fichier est supprimé du disque en plus de la ligne en base :
            # laisser des fichiers orphelins ferait grossir le stockage sans fin.
            piece.fichier.delete(save=False)
            piece.delete()
        messages.success(request, f'« {nom} » a été supprimé du dossier.')

    return redirect('suivi:detail_dossier', pk=dossier.pk)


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
