"""Fabriques minimales partagées par les tests."""

from django.contrib.auth import get_user_model

from suivi.models import Dossier, Projet, Soumission, UtilisateurProjet

Utilisateur = get_user_model()

MOT_DE_PASSE = 'MotDePasseTest2026!'


def creer_utilisateur(email, role, projets=(), actif=True, nom=None):
    utilisateur = Utilisateur.objects.create_user(
        email=email,
        password=MOT_DE_PASSE,
        nom_complet=nom or email.split('@')[0],
        role=role,
    )
    utilisateur.is_active = actif
    utilisateur.save()
    for projet in projets:
        UtilisateurProjet.objects.create(utilisateur=utilisateur, projet=projet)
    return utilisateur


def creer_projet(code, libelle=None, bailleur='Bailleur test'):
    return Projet.objects.create(
        code=code, libelle=libelle or f'Projet {code}', bailleur=bailleur
    )


def creer_dossier(projet, auteur, reference, **kwargs):
    kwargs.setdefault('type', Dossier.Type.APPEL_OFFRES)
    kwargs.setdefault('intitule', f'Dossier {reference}')
    return Dossier.objects.create(projet=projet, auteur=auteur, reference=reference, **kwargs)


def creer_soumission(dossier, auteur, date_envoi, date_reaction=None, issue=None,
                     motif_rejet='', numero=None):
    """Transmission du dossier au bailleur ; `numero` est déduit si omis."""
    if numero is None:
        numero = dossier.soumissions.count() + 1
    return Soumission.objects.create(
        dossier=dossier,
        numero=numero,
        date_envoi=date_envoi,
        date_reaction=date_reaction,
        issue=issue,
        motif_rejet=motif_rejet,
        auteur=auteur,
    )
