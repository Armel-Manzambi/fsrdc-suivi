"""
Garde-fou sur le rendu des gabarits.

Motivé par un vrai défaut : un commentaire `{# … #}` écrit sur plusieurs lignes
n'est **pas** interprété comme un commentaire par Django (cette syntaxe est
mono-ligne) et se retrouvait affiché tel quel dans le `<head>` de toutes les
pages. Ce test attrape cette famille d'erreurs sur les écrans principaux.
"""

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comptes.models import Utilisateur
from comptes.tests.factories import creer_dossier, creer_projet, creer_utilisateur

# Marqueurs qui ne doivent jamais apparaître dans une page rendue : syntaxe de
# template non interprétée, ou variable manquante.
MARQUEURS_INTERDITS = ['{#', '#}', '{%', '{{', 'TEMPLATE_STRING_IF_INVALID']


class RenduDesGabaritsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.dossier = creer_dossier(
            cls.projet, cls.admin, 'AO-1', date_expiration=timezone.localdate()
        )
        cls.archive = creer_dossier(
            cls.projet, cls.admin, 'AO-2', est_archive=True, motif_archivage='Doublon'
        )

    def _verifier(self, url, nom):
        reponse = self.client.get(url)
        self.assertEqual(reponse.status_code, 200, f'{nom} : statut inattendu')
        contenu = reponse.content.decode()
        for marqueur in MARQUEURS_INTERDITS:
            self.assertNotIn(
                marqueur, contenu,
                f'{nom} : « {marqueur} » apparaît dans la page rendue — '
                'syntaxe de gabarit non interprétée.',
            )

    def test_page_de_connexion(self):
        self._verifier(reverse('comptes:connexion'), 'connexion')

    def test_ecrans_authentifies(self):
        self.client.force_login(self.admin)
        pages = [
            (reverse('suivi:tableau_de_bord'), 'tableau de bord'),
            (reverse('suivi:liste_dossiers'), 'liste des dossiers'),
            (reverse('suivi:detail_dossier', args=[self.dossier.pk]), 'fiche dossier'),
            (reverse('suivi:detail_dossier', args=[self.archive.pk]), 'fiche archivée'),
            (reverse('suivi:creer_dossier'), 'création de dossier'),
            (reverse('suivi:modifier_dossier', args=[self.dossier.pk]), 'modification'),
            (reverse('suivi:archiver_dossier', args=[self.dossier.pk]), 'archivage'),
            (reverse('suivi:ajouter_relance', args=[self.dossier.pk]), 'relance'),
            (reverse('comptes:liste_utilisateurs'), 'liste des comptes'),
            (reverse('comptes:creation_utilisateur'), 'création de compte'),
            (reverse('comptes:modification_utilisateur', args=[self.admin.pk]), 'modification de compte'),
            (reverse('comptes:reinitialisation_mot_de_passe', args=[self.admin.pk]), 'réinitialisation'),
            (reverse('comptes:changement_mot_de_passe'), 'changement de mot de passe'),
        ]
        for url, nom in pages:
            with self.subTest(page=nom):
                self._verifier(url, nom)

    def test_le_logo_institutionnel_est_present(self):
        """§8 — l'identité visuelle du Fonds doit figurer sur les écrans."""
        self.client.force_login(self.admin)
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertContains(reponse, 'fsrdc-logo-entete.png')
        self.assertContains(reponse, 'alt="Fonds Social de la République Démocratique du Congo"')

    def test_le_logo_figure_sur_la_page_de_connexion(self):
        reponse = self.client.get(reverse('comptes:connexion'))
        self.assertContains(reponse, 'fsrdc-logo-connexion.png')
