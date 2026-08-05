"""
Tests des règles d'autorisation par rôle et par projet (§3, §10).

Ces tests portent sur la couche `comptes.permissions`, qui est l'unique point
de vérité pour la portée. Les tests de vues (test_vues.py) vérifient qu'aucune
route ne la contourne.
"""

from django.test import TestCase

from comptes import permissions
from comptes.models import Utilisateur
from comptes.tests.factories import creer_dossier, creer_projet, creer_utilisateur


class PorteeParProjetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.padcv = creer_projet('PADCV')
        cls.axis = creer_projet('AXIS')

        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.coordination = creer_utilisateur('coord@test.cd', Utilisateur.Role.COORDINATION)
        cls.projet_mono = creer_utilisateur(
            'mono@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.projet_multi = creer_utilisateur(
            'multi@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc, cls.padcv]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.axis]
        )
        cls.sans_projet = creer_utilisateur('orphelin@test.cd', Utilisateur.Role.PROJET)
        cls.desactive = creer_utilisateur(
            'desactive@test.cd', Utilisateur.Role.COORDINATION, actif=False
        )

        cls.d_pagdc = creer_dossier(cls.pagdc, cls.admin, 'AO-PAGDC-1')
        cls.d_padcv = creer_dossier(cls.padcv, cls.admin, 'AO-PADCV-1')
        cls.d_axis = creer_dossier(cls.axis, cls.admin, 'AO-AXIS-1')
        cls.d_archive = creer_dossier(cls.pagdc, cls.admin, 'AO-PAGDC-2', est_archive=True)

    # --- projets_visibles ---

    def test_admin_voit_tous_les_projets(self):
        self.assertEqual(permissions.projets_visibles(self.admin).count(), 3)

    def test_coordination_voit_tous_les_projets(self):
        self.assertEqual(permissions.projets_visibles(self.coordination).count(), 3)

    def test_role_projet_ne_voit_que_ses_projets(self):
        codes = set(permissions.projets_visibles(self.projet_mono).values_list('code', flat=True))
        self.assertEqual(codes, {'PAGDC'})

    def test_role_projet_multi_voit_ses_deux_projets(self):
        codes = set(permissions.projets_visibles(self.projet_multi).values_list('code', flat=True))
        self.assertEqual(codes, {'PAGDC', 'PADCV'})

    def test_lecteur_est_restreint_comme_un_role_projet(self):
        codes = set(permissions.projets_visibles(self.lecteur).values_list('code', flat=True))
        self.assertEqual(codes, {'AXIS'})

    def test_utilisateur_sans_projet_ne_voit_rien(self):
        self.assertEqual(permissions.projets_visibles(self.sans_projet).count(), 0)

    def test_compte_desactive_ne_voit_rien_malgre_portee_totale(self):
        self.assertEqual(permissions.projets_visibles(self.desactive).count(), 0)
        self.assertEqual(permissions.dossiers_visibles(self.desactive).count(), 0)

    # --- dossiers_visibles ---

    def test_dossiers_visibles_suit_la_portee_projet(self):
        references = set(
            permissions.dossiers_visibles(self.projet_mono).values_list('reference', flat=True)
        )
        self.assertEqual(references, {'AO-PAGDC-1'})

    def test_dossiers_visibles_exclut_les_archives_par_defaut(self):
        references = set(
            permissions.dossiers_visibles(self.admin).values_list('reference', flat=True)
        )
        self.assertNotIn('AO-PAGDC-2', references)

    def test_dossiers_visibles_inclut_les_archives_a_la_demande(self):
        references = set(
            permissions.dossiers_visibles(self.admin, inclure_archives=True)
            .values_list('reference', flat=True)
        )
        self.assertIn('AO-PAGDC-2', references)

    def test_les_archives_restent_soumises_a_la_portee(self):
        references = set(
            permissions.dossiers_visibles(self.lecteur, inclure_archives=True)
            .values_list('reference', flat=True)
        )
        self.assertEqual(references, {'AO-AXIS-1'})

    # --- droits d'écriture ---

    def test_lecteur_ne_peut_pas_ecrire(self):
        self.assertFalse(permissions.peut_ecrire(self.lecteur))
        self.assertFalse(permissions.peut_ecrire_sur(self.lecteur, self.axis))

    def test_role_projet_peut_ecrire_sur_son_projet_seulement(self):
        self.assertTrue(permissions.peut_ecrire_sur(self.projet_mono, self.pagdc))
        self.assertFalse(permissions.peut_ecrire_sur(self.projet_mono, self.padcv))

    def test_coordination_peut_ecrire_sur_tous_les_projets(self):
        for projet in (self.pagdc, self.padcv, self.axis):
            self.assertTrue(permissions.peut_ecrire_sur(self.coordination, projet))

    def test_dossier_archive_non_modifiable(self):
        self.assertFalse(permissions.peut_modifier_dossier(self.admin, self.d_archive))
        self.assertTrue(permissions.peut_modifier_dossier(self.admin, self.d_pagdc))

    def test_compte_desactive_ne_peut_pas_ecrire(self):
        self.assertFalse(permissions.peut_ecrire(self.desactive))

    # --- gestion des comptes ---

    def test_seul_admin_gere_les_comptes(self):
        self.assertTrue(permissions.peut_gerer_comptes(self.admin))
        for utilisateur in (self.coordination, self.projet_mono, self.lecteur):
            self.assertFalse(permissions.peut_gerer_comptes(utilisateur))

    def test_seul_admin_gere_les_projets(self):
        self.assertTrue(permissions.peut_gerer_projets(self.admin))
        self.assertFalse(permissions.peut_gerer_projets(self.coordination))
