"""
Tests des vues : authentification, et surtout vérification qu'aucune route
ne contourne la portée par projet lors d'un accès direct par URL (§3).
"""

from django.test import TestCase
from django.urls import reverse

from comptes.models import Utilisateur
from comptes.tests.factories import MOT_DE_PASSE, creer_projet, creer_utilisateur
from suivi.models import UtilisateurProjet


class AuthentificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.utilisateur = creer_utilisateur(
            'utilisateur@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )
        cls.desactive = creer_utilisateur(
            'inactif@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet], actif=False
        )

    def test_page_protegee_redirige_vers_connexion(self):
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertRedirects(
            reponse,
            f"{reverse('comptes:connexion')}?next={reverse('suivi:tableau_de_bord')}",
        )

    def test_connexion_reussie(self):
        reponse = self.client.post(
            reverse('comptes:connexion'),
            {'username': 'utilisateur@test.cd', 'password': MOT_DE_PASSE},
        )
        self.assertRedirects(reponse, reverse('suivi:tableau_de_bord'))

    def test_connexion_mot_de_passe_incorrect(self):
        reponse = self.client.post(
            reverse('comptes:connexion'),
            {'username': 'utilisateur@test.cd', 'password': 'mauvais'},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'Adresse e-mail ou mot de passe incorrect.')

    def test_compte_desactive_ne_peut_pas_se_connecter(self):
        reponse = self.client.post(
            reverse('comptes:connexion'),
            {'username': 'inactif@test.cd', 'password': MOT_DE_PASSE},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(reponse.wsgi_request.user.is_authenticated)


class AccesGestionComptesTests(TestCase):
    """La gestion des comptes doit être inaccessible hors rôle ADMIN, y compris
    par saisie directe de l'URL — pas seulement masquée dans le menu."""

    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.coordination = creer_utilisateur('coord@test.cd', Utilisateur.Role.COORDINATION)
        cls.chef_projet = creer_utilisateur(
            'projet@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.projet]
        )

    def _urls_administration(self):
        return [
            reverse('comptes:liste_utilisateurs'),
            reverse('comptes:creation_utilisateur'),
            reverse('comptes:modification_utilisateur', args=[self.lecteur.pk]),
            reverse('comptes:reinitialisation_mot_de_passe', args=[self.lecteur.pk]),
        ]

    def test_admin_accede_a_la_gestion_des_comptes(self):
        self.client.force_login(self.admin)
        for url in self._urls_administration():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_coordination_refusee_sur_la_gestion_des_comptes(self):
        self.client.force_login(self.coordination)
        for url in self._urls_administration():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_role_projet_et_lecteur_refuses(self):
        for utilisateur in (self.chef_projet, self.lecteur):
            self.client.force_login(utilisateur)
            for url in self._urls_administration():
                with self.subTest(utilisateur=utilisateur.email, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)

    def test_non_admin_ne_peut_pas_creer_un_compte_en_post(self):
        """Le refus doit porter sur l'action, pas seulement sur l'affichage."""
        self.client.force_login(self.coordination)
        reponse = self.client.post(
            reverse('comptes:creation_utilisateur'),
            {
                'email': 'intrus@test.cd',
                'nom_complet': 'Intrus',
                'role': Utilisateur.Role.ADMIN,
                'password1': 'MotDePasseTest2026!',
                'password2': 'MotDePasseTest2026!',
            },
        )
        self.assertEqual(reponse.status_code, 403)
        self.assertFalse(Utilisateur.objects.filter(email='intrus@test.cd').exists())

    def test_non_admin_ne_peut_pas_reinitialiser_un_mot_de_passe_en_post(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.post(
            reverse('comptes:reinitialisation_mot_de_passe', args=[self.admin.pk]),
            {'nouveau_mot_de_passe': 'NouveauMotDePasse1!', 'confirmation': 'NouveauMotDePasse1!'},
        )
        self.assertEqual(reponse.status_code, 403)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.check_password('NouveauMotDePasse1!'))


class PorteeTableauDeBordTests(TestCase):
    """Le tableau de bord ne doit compter que les dossiers de la portée (§7.1)."""

    @classmethod
    def setUpTestData(cls):
        from comptes.tests.factories import creer_dossier

        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.chef_projet = creer_utilisateur(
            'projet@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )

        creer_dossier(cls.pagdc, cls.admin, 'AO-1')
        creer_dossier(cls.pagdc, cls.admin, 'AO-2')
        creer_dossier(cls.axis, cls.admin, 'AO-3')

    def test_admin_compte_tous_les_dossiers(self):
        self.client.force_login(self.admin)
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertEqual(reponse.context['indicateurs'].total, 3)

    def test_role_projet_ne_compte_que_ses_dossiers(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertEqual(reponse.context['indicateurs'].total, 2)


class SynchronisationProjetsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.padcv = creer_projet('PADCV')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_creation_avec_attribution_de_projets(self):
        reponse = self.client.post(
            reverse('comptes:creation_utilisateur'),
            {
                'email': 'nouveau@test.cd',
                'nom_complet': 'Nouveau Référent',
                'role': Utilisateur.Role.PROJET,
                'projets': [self.pagdc.pk, self.padcv.pk],
                'notifications_actives': 'on',
                'password1': 'MotDePasseTest2026!',
                'password2': 'MotDePasseTest2026!',
            },
        )
        self.assertRedirects(reponse, reverse('comptes:liste_utilisateurs'))
        nouveau = Utilisateur.objects.get(email='nouveau@test.cd')
        codes = set(
            UtilisateurProjet.objects.filter(utilisateur=nouveau).values_list(
                'projet__code', flat=True
            )
        )
        self.assertEqual(codes, {'PAGDC', 'PADCV'})

    def test_role_restreint_sans_projet_est_refuse(self):
        reponse = self.client.post(
            reverse('comptes:creation_utilisateur'),
            {
                'email': 'orphelin@test.cd',
                'nom_complet': 'Sans Projet',
                'role': Utilisateur.Role.LECTEUR,
                'password1': 'MotDePasseTest2026!',
                'password2': 'MotDePasseTest2026!',
            },
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(Utilisateur.objects.filter(email='orphelin@test.cd').exists())

    def test_retrait_d_un_projet_lors_de_la_modification(self):
        cible = creer_utilisateur(
            'cible@test.cd', Utilisateur.Role.PROJET, projets=[self.pagdc, self.padcv]
        )
        self.client.post(
            reverse('comptes:modification_utilisateur', args=[cible.pk]),
            {
                'email': cible.email,
                'nom_complet': cible.nom_complet,
                'role': Utilisateur.Role.PROJET,
                'is_active': 'on',
                'projets': [self.pagdc.pk],
            },
        )
        codes = set(
            UtilisateurProjet.objects.filter(utilisateur=cible).values_list(
                'projet__code', flat=True
            )
        )
        self.assertEqual(codes, {'PAGDC'})

    def test_passage_a_un_role_a_portee_totale_efface_les_attributions(self):
        """Garder des attributions pour un COORDINATION serait trompeur."""
        cible = creer_utilisateur('cible@test.cd', Utilisateur.Role.PROJET, projets=[self.pagdc])
        self.client.post(
            reverse('comptes:modification_utilisateur', args=[cible.pk]),
            {
                'email': cible.email,
                'nom_complet': cible.nom_complet,
                'role': Utilisateur.Role.COORDINATION,
                'is_active': 'on',
            },
        )
        self.assertEqual(UtilisateurProjet.objects.filter(utilisateur=cible).count(), 0)
