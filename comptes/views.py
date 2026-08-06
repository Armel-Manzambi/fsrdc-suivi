"""
Vues d'authentification et de gestion des comptes (§3, §7.1).

La gestion des comptes est doublée par l'admin Django (accessible au seul
ADMIN), mais ces vues offrent un parcours en français, cohérent avec le reste
de l'application et sans exposer l'admin aux utilisateurs courants.
"""

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, UpdateView

from comptes import permissions
from comptes.forms import (
    ConnexionForm,
    ReinitialisationMotDePasseForm,
    UtilisateurCreationForm,
    UtilisateurModificationForm,
)
from comptes.mixins import AdministrateurRequisMixin, ConnexionRequiseMixin
from comptes.models import Utilisateur


class ConnexionView(LoginView):
    template_name = 'comptes/connexion.html'
    authentication_form = ConnexionForm
    redirect_authenticated_user = True


class DeconnexionView(LogoutView):
    pass


class ChangementMotDePasseView(ConnexionRequiseMixin, PasswordChangeView):
    """Changement de son propre mot de passe par l'utilisateur connecté."""

    template_name = 'comptes/changement_mot_de_passe.html'
    success_url = reverse_lazy('suivi:tableau_de_bord')

    def form_valid(self, form):
        messages.success(self.request, 'Votre mot de passe a été modifié.')
        return super().form_valid(form)


def _synchroniser_projets(utilisateur, projets):
    """
    Aligne les attributions de projets sur la sélection du formulaire.

    Les rôles à portée totale (ADMIN, COORDINATION) voient déjà tous les
    projets : on ne leur crée aucune attribution, qui serait trompeuse.
    """
    from suivi.models import UtilisateurProjet

    if utilisateur.a_portee_totale():
        UtilisateurProjet.objects.filter(utilisateur=utilisateur).delete()
        return

    projets_voulus = {p.pk for p in projets}
    UtilisateurProjet.objects.filter(utilisateur=utilisateur).exclude(
        projet__in=projets_voulus
    ).delete()
    existants = set(
        UtilisateurProjet.objects.filter(utilisateur=utilisateur).values_list('projet_id', flat=True)
    )
    UtilisateurProjet.objects.bulk_create(
        [
            UtilisateurProjet(utilisateur=utilisateur, projet_id=pk)
            for pk in projets_voulus - existants
        ]
    )


class ListeUtilisateursView(AdministrateurRequisMixin, ListView):
    model = Utilisateur
    template_name = 'comptes/liste_utilisateurs.html'
    context_object_name = 'utilisateurs'
    paginate_by = 25

    def get_queryset(self):
        return Utilisateur.objects.prefetch_related('projets_attribues__projet')


class CreationUtilisateurView(AdministrateurRequisMixin, CreateView):
    model = Utilisateur
    form_class = UtilisateurCreationForm
    template_name = 'comptes/formulaire_utilisateur.html'
    success_url = reverse_lazy('comptes:liste_utilisateurs')

    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        _synchroniser_projets(self.object, form.cleaned_data['projets'])
        messages.success(self.request, f'Le compte de {self.object.nom_complet} a été créé.')
        return response

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte['titre'] = 'Créer un compte'
        return contexte


class ModificationUtilisateurView(AdministrateurRequisMixin, UpdateView):
    model = Utilisateur
    form_class = UtilisateurModificationForm
    template_name = 'comptes/formulaire_utilisateur.html'
    success_url = reverse_lazy('comptes:liste_utilisateurs')

    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        _synchroniser_projets(self.object, form.cleaned_data['projets'])
        messages.success(self.request, f'Le compte de {self.object.nom_complet} a été modifié.')
        return response

    def get_context_data(self, **kwargs):
        contexte = super().get_context_data(**kwargs)
        contexte['titre'] = f'Modifier le compte de {self.object.nom_complet}'
        return contexte


@login_required
def reinitialiser_mot_de_passe(request, pk):
    """
    Réinitialisation d'un mot de passe par l'administrateur (§8).

    `@login_required` en plus de la vérification de rôle : la redirection vers
    la page de connexion est ainsi cohérente avec le reste de l'application, et
    la protection ne repose pas sur le seul contrôle écrit dans le corps de la
    fonction — qu'une réécriture pourrait supprimer sans qu'on s'en aperçoive.
    """
    if not permissions.peut_gerer_comptes(request.user):
        raise PermissionDenied("Cette action est réservée à l'administrateur de l'application.")

    utilisateur = get_object_or_404(Utilisateur, pk=pk)

    if request.method == 'POST':
        form = ReinitialisationMotDePasseForm(utilisateur, request.POST)
        if form.is_valid():
            utilisateur.set_password(form.cleaned_data['nouveau_mot_de_passe'])
            utilisateur.save()
            # Si l'administrateur change son propre mot de passe, éviter de le déconnecter.
            if utilisateur.pk == request.user.pk:
                update_session_auth_hash(request, utilisateur)
            messages.success(
                request,
                f'Le mot de passe de {utilisateur.nom_complet} a été réinitialisé. '
                'Communiquez-le lui par un canal sûr et demandez-lui de le changer.',
            )
            return redirect('comptes:liste_utilisateurs')
    else:
        form = ReinitialisationMotDePasseForm(utilisateur)

    return render(
        request,
        'comptes/reinitialisation_mot_de_passe.html',
        {'form': form, 'utilisateur_cible': utilisateur},
    )
