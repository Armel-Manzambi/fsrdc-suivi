"""
Tests des indicateurs du tableau de bord (§7.1, §7.2.6).

Vérifient notamment que le tableau de bord reste filtré par la portée de
l'utilisateur — exigence explicite de §7.1 — et que les mesures liées au cycle
de resoumission sont justes.
"""

import datetime

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comptes import permissions
from comptes.models import Utilisateur
from comptes.tests.factories import (
    creer_dossier,
    creer_projet,
    creer_soumission,
    creer_utilisateur,
)
from suivi.indicateurs import calculer_indicateurs
from suivi.models import Dossier


def jours(n):
    return datetime.timedelta(days=n)


class IndicateursTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = timezone.localdate()
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )

        # Validé en une soumission, réaction en 10 jours.
        valide = creer_dossier(
            cls.pagdc, cls.admin, 'AO-VALIDE',
            date_expiration=cls.aujourdhui - jours(60),
            date_fin_evaluation=cls.aujourdhui - jours(50),
        )
        creer_soumission(
            valide, cls.admin, cls.aujourdhui - jours(40),
            date_reaction=cls.aujourdhui - jours(30), issue=Dossier.Issue.VALIDE,
        )

        # Rejeté puis resoumis et validé : deux soumissions, réactions 20 et 5 jours.
        resoumis = creer_dossier(
            cls.pagdc, cls.admin, 'AO-RESOUMIS',
            date_expiration=cls.aujourdhui - jours(80),
            date_fin_evaluation=cls.aujourdhui - jours(60),
        )
        creer_soumission(
            resoumis, cls.admin, cls.aujourdhui - jours(55),
            date_reaction=cls.aujourdhui - jours(35), issue=Dossier.Issue.REJETE,
            motif_rejet='À corriger.',
        )
        creer_soumission(
            resoumis, cls.admin, cls.aujourdhui - jours(30),
            date_reaction=cls.aujourdhui - jours(25), issue=Dossier.Issue.VALIDE,
        )

        # En alerte : à relancer.
        a_relancer = creer_dossier(cls.pagdc, cls.admin, 'AO-RELANCE')
        creer_soumission(a_relancer, cls.admin, cls.aujourdhui - jours(40))

        # Hors portée du référent PAGDC.
        creer_dossier(cls.axis, cls.admin, 'AO-AXIS', date_expiration=cls.aujourdhui - jours(30))

    def _indicateurs(self, utilisateur):
        dossiers = (
            permissions.dossiers_visibles(utilisateur)
            .select_related('projet')
            .prefetch_related('soumissions')
        )
        return calculer_indicateurs(dossiers, self.aujourdhui)

    def test_total_limite_a_la_portee(self):
        self.assertEqual(self._indicateurs(self.admin).total, 4)
        self.assertEqual(self._indicateurs(self.referent).total, 3)

    def test_delai_moyen_de_reaction_compte_chaque_soumission(self):
        """Moyenner par dossier masquerait les cycles de resoumission."""
        # Réactions : 10, 20 et 5 jours → moyenne 11,7.
        self.assertEqual(self._indicateurs(self.referent).delai_moyen_reaction, 11.7)

    def test_delai_moyen_d_evaluation(self):
        # Écarts expiration → fin d'évaluation : 10 et 20 jours.
        self.assertEqual(self._indicateurs(self.referent).delai_moyen_evaluation, 15.0)

    def test_dossiers_ayant_subi_un_rejet(self):
        self.assertEqual(self._indicateurs(self.referent).dossiers_avec_rejet, 1)

    def test_nombre_moyen_de_soumissions(self):
        # Trois dossiers transmis : 1, 2 et 1 soumissions → 1,3.
        self.assertEqual(self._indicateurs(self.referent).soumissions_moyennes, 1.3)

    def test_taux_de_validation(self):
        # 2 dossiers validés sur 3 dans la portée du référent.
        self.assertEqual(self._indicateurs(self.referent).taux_validation, 66.7)

    def test_repartition_par_projet_limitee_a_la_portee(self):
        codes = [ligne.code for ligne in self._indicateurs(self.referent).par_projet]
        self.assertEqual(codes, ['PAGDC'])

        lignes = {l.code: l for l in self._indicateurs(self.admin).par_projet}
        self.assertEqual(lignes['PAGDC'].dossiers, 3)
        self.assertEqual(lignes['PAGDC'].rejets, 1)
        self.assertEqual(lignes['PAGDC'].valides, 2)
        self.assertEqual(lignes['AXIS'].dossiers, 1)

    def test_comptage_des_alertes(self):
        # AO-RELANCE (à relancer) et AO-AXIS (à évaluer) pour l'admin.
        self.assertEqual(self._indicateurs(self.admin).en_alerte, 2)
        self.assertEqual(self._indicateurs(self.referent).en_alerte, 1)

    def test_portefeuille_vide_ne_plante_pas(self):
        orphelin = creer_utilisateur('orphelin@test.cd', Utilisateur.Role.PROJET)
        indicateurs = self._indicateurs(orphelin)
        self.assertEqual(indicateurs.total, 0)
        self.assertIsNone(indicateurs.delai_moyen_reaction)
        self.assertIsNone(indicateurs.taux_validation)


class VueTableauDeBordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        creer_dossier(cls.projet, cls.admin, 'AO-1',
                      date_expiration=timezone.localdate() - jours(30))

    def test_la_vue_expose_les_indicateurs(self):
        self.client.force_login(self.admin)
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.context['indicateurs'].total, 1)
        self.assertContains(reponse, 'Indicateurs de performance')
        self.assertContains(reponse, 'Répartition par projet')

    def test_nombre_de_requetes_maitrise(self):
        """Garde-fou anti N+1 : le tableau de bord parcourt tous les dossiers."""
        for i in range(20):
            dossier = creer_dossier(self.projet, self.admin, f'AO-N{i}')
            creer_soumission(dossier, self.admin, timezone.localdate() - jours(5))

        self.client.force_login(self.admin)
        # Session, utilisateur, portée, dossiers, soumissions, paramètres, et
        # le compteur d'offres à rattacher affiché dans la navigation.
        # Le total ne doit pas croître avec le nombre de dossiers.
        with self.assertNumQueries(7):
            self.client.get(reverse('suivi:tableau_de_bord'))
