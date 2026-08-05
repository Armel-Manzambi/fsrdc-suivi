"""
Tests de la gestion des projets hors administration Django (§7.1).

L'exigence est explicite : « ajout d'un projet sans intervention technique ».
Les délais propres au projet doivent donc se régler depuis le même écran, sans
passer par la table `Parametre`.
"""

from django.test import TestCase
from django.urls import reverse

from comptes.models import Utilisateur
from comptes.tests.factories import creer_dossier, creer_projet, creer_utilisateur
from suivi.models import Parametre, Projet
from suivi.statuts import ResolveurDelais


class AccesGestionProjetsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.coordination = creer_utilisateur('coord@test.cd', Utilisateur.Role.COORDINATION)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )

    def _urls(self):
        return [
            reverse('suivi:liste_projets'),
            reverse('suivi:creer_projet'),
            reverse('suivi:modifier_projet', args=[self.projet.pk]),
        ]

    def test_admin_accede(self):
        self.client.force_login(self.admin)
        for url in self._urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_coordination_refusee(self):
        """La Coordination écrit sur tous les dossiers, mais ne gère pas les projets (§3)."""
        self.client.force_login(self.coordination)
        for url in self._urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_referent_refuse(self):
        self.client.force_login(self.referent)
        for url in self._urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_creation_refusee_en_post_pour_un_non_admin(self):
        self.client.force_login(self.coordination)
        reponse = self.client.post(
            reverse('suivi:creer_projet'),
            {'code': 'INTRUS', 'libelle': 'Projet intrus', 'bailleur': 'X', 'actif': 'on'},
        )
        self.assertEqual(reponse.status_code, 403)
        self.assertFalse(Projet.objects.filter(code='INTRUS').exists())


class CreationProjetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)

    def setUp(self):
        self.client.force_login(self.admin)

    def _poster(self, **surcharges):
        donnees = {
            'code': 'NOUVEAU',
            'libelle': 'Projet de démonstration',
            'bailleur': 'Banque Africaine de Développement',
            'actif': 'on',
        }
        donnees.update(surcharges)
        return self.client.post(reverse('suivi:creer_projet'), donnees)

    def test_creation_nominale(self):
        reponse = self._poster()
        self.assertEqual(reponse.status_code, 302)

        projet = Projet.objects.get(code='NOUVEAU')
        self.assertEqual(projet.libelle, 'Projet de démonstration')
        self.assertTrue(projet.actif)
        # Sans délai saisi, aucune surcharge : le projet suit les valeurs générales.
        self.assertEqual(Parametre.objects.filter(projet=projet).count(), 0)

    def test_le_sigle_est_normalise_en_majuscules(self):
        self._poster(code='  padcv  ')
        self.assertTrue(Projet.objects.filter(code='PADCV').exists())

    def test_sigle_deja_utilise_refuse(self):
        creer_projet('PAGDC')
        reponse = self._poster(code='pagdc')
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'déjà utilisé')
        self.assertEqual(Projet.objects.filter(code__iexact='PAGDC').count(), 1)

    def test_creation_avec_delais_propres(self):
        self._poster(delai_relance_bailleur=21, delai_correction_resoumission=14)

        projet = Projet.objects.get(code='NOUVEAU')
        surcharges = {
            p.cle: p.valeur for p in Parametre.objects.filter(projet=projet)
        }
        self.assertEqual(surcharges[Parametre.Cle.DELAI_RELANCE_BAILLEUR], '21')
        self.assertEqual(surcharges[Parametre.Cle.DELAI_CORRECTION_RESOUMISSION], '14')
        self.assertNotIn(Parametre.Cle.PREAVIS_EXPIRATION, surcharges)

    def test_les_delais_saisis_sont_reellement_appliques(self):
        """Le réglage doit produire un effet sur le calcul, pas seulement exister."""
        self._poster(delai_relance_bailleur=21)
        projet = Projet.objects.get(code='NOUVEAU')

        delais = ResolveurDelais().pour_projet(projet.pk)
        self.assertEqual(delais.relance_bailleur, 21)
        self.assertEqual(delais.avant_evaluation, 3)  # valeur générale

    def test_delai_negatif_refuse(self):
        reponse = self._poster(delai_relance_bailleur=-5)
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(Projet.objects.filter(code='NOUVEAU').exists())

    def test_delai_aberrant_refuse(self):
        reponse = self._poster(preavis_expiration=5000)
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(Projet.objects.filter(code='NOUVEAU').exists())


class ModificationProjetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.projet = creer_projet('PAGDC', libelle='Ancien libellé')

    def setUp(self):
        self.client.force_login(self.admin)

    def _modifier(self, **surcharges):
        donnees = {
            'code': self.projet.code,
            'libelle': self.projet.libelle,
            'bailleur': self.projet.bailleur,
            'actif': 'on',
        }
        donnees.update(surcharges)
        return self.client.post(
            reverse('suivi:modifier_projet', args=[self.projet.pk]), donnees
        )

    def test_modification_du_libelle(self):
        self._modifier(libelle='Nouveau libellé')
        self.projet.refresh_from_db()
        self.assertEqual(self.projet.libelle, 'Nouveau libellé')

    def test_les_delais_existants_sont_pre_remplis(self):
        Parametre.objects.create(
            projet=self.projet, cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='21'
        )
        reponse = self.client.get(reverse('suivi:modifier_projet', args=[self.projet.pk]))
        self.assertEqual(
            reponse.context['formulaire'].fields['delai_relance_bailleur'].initial, 21
        )

    def test_vider_un_delai_supprime_la_surcharge(self):
        """Sans cela, un réglage resterait actif alors que le champ paraît vide."""
        Parametre.objects.create(
            projet=self.projet, cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='21'
        )
        self._modifier(delai_relance_bailleur='')

        self.assertEqual(
            Parametre.objects.filter(
                projet=self.projet, cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR
            ).count(),
            0,
        )
        self.assertEqual(ResolveurDelais().pour_projet(self.projet.pk).relance_bailleur, 14)

    def test_modification_d_un_delai_existant(self):
        Parametre.objects.create(
            projet=self.projet, cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='21'
        )
        self._modifier(delai_relance_bailleur=30)

        self.assertEqual(
            Parametre.objects.get(
                projet=self.projet, cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR
            ).valeur,
            '30',
        )

    def test_desactiver_un_projet_conserve_ses_dossiers(self):
        creer_dossier(self.projet, self.admin, 'AO-1')
        self._modifier(actif='')

        self.projet.refresh_from_db()
        self.assertFalse(self.projet.actif)
        self.assertEqual(self.projet.dossiers.count(), 1)

    def test_un_projet_inactif_n_est_plus_proposé_a_la_creation(self):
        self._modifier(actif='')
        reponse = self.client.get(reverse('suivi:creer_dossier'))
        choix = reponse.context['formulaire'].fields['projet'].queryset
        self.assertNotIn(self.projet, choix)

    def test_la_liste_affiche_le_nombre_de_dossiers_actifs(self):
        creer_dossier(self.projet, self.admin, 'AO-1')
        creer_dossier(self.projet, self.admin, 'AO-2', est_archive=True)

        reponse = self.client.get(reverse('suivi:liste_projets'))
        projet = reponse.context['projets'].get(pk=self.projet.pk)
        self.assertEqual(projet.nombre_dossiers, 1)

    def test_le_lien_figure_dans_la_navigation_de_l_admin(self):
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertContains(reponse, reverse('suivi:liste_projets'))
