"""
Tests des extensions de §7.3 : vues calendrier et colonnes, application
installable, tableau de bord public.

Le tableau public est le point sensible : il s'ouvre sans authentification, sur
des données issues de dossiers de passation de marchés. Les tests vérifient donc
explicitement **ce qui ne doit pas y figurer**.
"""

import datetime
import json

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from comptes.models import Utilisateur
from comptes.tests.factories import (
    creer_dossier,
    creer_projet,
    creer_soumission,
    creer_utilisateur,
)
from suivi.models import Dossier
from suivi.vues_alternatives import libelle_mois, mois_precedent, mois_suivant


def jours(n):
    return datetime.timedelta(days=n)


class NavigationDesMoisTests(TestCase):
    def test_passage_d_annee(self):
        self.assertEqual(mois_precedent(2026, 1), (2025, 12))
        self.assertEqual(mois_suivant(2026, 12), (2027, 1))

    def test_mois_courants(self):
        self.assertEqual(mois_precedent(2026, 8), (2026, 7))
        self.assertEqual(mois_suivant(2026, 8), (2026, 9))

    def test_libelle_en_francais(self):
        self.assertEqual(libelle_mois(2026, 8), 'août 2026')
        self.assertEqual(libelle_mois(2026, 12), 'décembre 2026')


class CalendrierTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = timezone.localdate()
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        creer_dossier(cls.pagdc, cls.admin, 'AO-PAGDC',
                      date_expiration=cls.aujourdhui + jours(3))
        creer_dossier(cls.axis, cls.admin, 'AO-AXIS',
                      date_expiration=cls.aujourdhui + jours(4))
        # Sans date d'expiration : ne peut figurer dans aucun mois.
        creer_dossier(cls.pagdc, cls.admin, 'AO-SANS-DATE')

    def setUp(self):
        self.client.force_login(self.admin)

    def test_la_grille_couvre_des_semaines_completes(self):
        reponse = self.client.get(reverse('suivi:calendrier_dossiers'))
        self.assertEqual(reponse.status_code, 200)
        for semaine in reponse.context['grille']:
            self.assertEqual(len(semaine), 7)

    def test_le_calendrier_respecte_la_portee(self):
        self.client.force_login(self.referent)
        reponse = self.client.get(reverse('suivi:calendrier_dossiers'))
        self.assertContains(reponse, 'AO-PAGDC')
        self.assertNotContains(reponse, 'AO-AXIS')

    def test_un_dossier_sans_expiration_n_apparait_pas(self):
        reponse = self.client.get(reverse('suivi:calendrier_dossiers'))
        self.assertNotContains(reponse, 'AO-SANS-DATE')

    def test_navigation_entre_mois(self):
        reponse = self.client.get(
            reverse('suivi:calendrier_dossiers'), {'annee': 2026, 'mois': 1}
        )
        self.assertEqual(reponse.context['libelle_mois'], 'janvier 2026')
        self.assertEqual(reponse.context['precedent']['libelle'], 'décembre 2025')

    def test_parametres_invalides_retombent_sur_le_mois_courant(self):
        """Une URL trafiquée ne doit pas produire d'erreur."""
        for parametres in [{'mois': 99}, {'mois': 'juin'}, {'annee': 1200}, {'annee': 'x'}]:
            with self.subTest(parametres=parametres):
                reponse = self.client.get(reverse('suivi:calendrier_dossiers'), parametres)
                self.assertEqual(reponse.status_code, 200)

    def test_calendrier_refuse_sans_connexion(self):
        self.client.logout()
        reponse = self.client.get(reverse('suivi:calendrier_dossiers'))
        self.assertEqual(reponse.status_code, 302)


class ColonnesStatutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = timezone.localdate()
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        creer_dossier(cls.pagdc, cls.admin, 'AO-1',
                      date_expiration=cls.aujourdhui - jours(30))
        creer_dossier(cls.axis, cls.admin, 'AO-AXIS')

    def setUp(self):
        self.client.force_login(self.admin)

    def test_toutes_les_colonnes_sont_presentes(self):
        """Une colonne vide reste affichée : son absence masquerait l'étape."""
        from suivi.statuts import ORDRE_AFFICHAGE

        reponse = self.client.get(reverse('suivi:colonnes_statut'))
        self.assertEqual(len(reponse.context['colonnes']), len(ORDRE_AFFICHAGE))

    def test_chaque_dossier_apparait_une_seule_fois(self):
        reponse = self.client.get(reverse('suivi:colonnes_statut'))
        total = sum(c['nombre'] for c in reponse.context['colonnes'])
        self.assertEqual(total, reponse.context['total'])

    def test_les_colonnes_respectent_la_portee(self):
        self.client.force_login(self.referent)
        reponse = self.client.get(reverse('suivi:colonnes_statut'))
        self.assertEqual(reponse.context['total'], 1)
        self.assertNotContains(reponse, 'AO-AXIS')


class ApplicationInstallableTests(TestCase):
    """§7.3 — PWA."""

    def setUp(self):
        self.projet = creer_projet('PAGDC')
        self.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        self.client.force_login(self.admin)

    def test_le_manifeste_est_reference(self):
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertContains(reponse, 'manifeste.json')
        self.assertContains(reponse, 'theme-color')

    def test_le_manifeste_est_valide(self):
        from django.conf import settings

        chemin = settings.BASE_DIR / 'static' / 'manifeste.json'
        manifeste = json.loads(chemin.read_text(encoding='utf-8'))

        self.assertEqual(manifeste['lang'], 'fr')
        self.assertEqual(manifeste['display'], 'standalone')
        self.assertTrue(manifeste['icons'])
        # Une icône « maskable » est nécessaire : les systèmes recadrent en
        # cercle, et sans marge les armoiries seraient rognées.
        self.assertTrue(
            any(i.get('purpose') == 'maskable' for i in manifeste['icons'])
        )

    def test_le_service_worker_est_servi_depuis_la_racine(self):
        """Un service worker ne s'applique qu'au dossier dont il provient."""
        reponse = self.client.get('/service-worker.js')
        self.assertEqual(reponse.status_code, 200)
        self.assertIn('javascript', reponse['Content-Type'])
        self.assertEqual(reponse['Service-Worker-Allowed'], '/')

    def test_le_service_worker_n_est_pas_mis_en_cache(self):
        """
        Son URL doit rester stable et son contenu frais : c'est en comparant ce
        qui est servi ici que le navigateur détecte une nouvelle version.
        """
        reponse = self.client.get('/service-worker.js')
        self.assertIn('no-cache', reponse['Cache-Control'])

    def test_le_service_worker_est_accessible_sans_connexion(self):
        """Il est chargé par le navigateur, pas par une session applicative."""
        self.client.logout()
        self.assertEqual(self.client.get('/service-worker.js').status_code, 200)

    @override_settings(DEBUG=True)
    def test_pas_de_service_worker_en_developpement(self):
        """Sinon un cache servirait des feuilles de style périmées."""
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertNotContains(reponse, 'serviceWorker')

    @override_settings(DEBUG=False)
    def test_service_worker_enregistre_en_production(self):
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertContains(reponse, 'serviceWorker')

    def test_le_service_worker_ne_met_pas_les_pages_en_cache(self):
        """
        Servir une page de suivi depuis un cache afficherait des échéances
        périmées sans le signaler — le défaut même que l'application corrige.
        """
        from django.conf import settings

        source = (settings.BASE_DIR / 'static' / 'js' / 'service-worker.js').read_text(
            encoding='utf-8'
        )
        self.assertIn("includes('/static/')", source)
        self.assertIn("requete.method !== 'GET'", source)


@override_settings(TABLEAU_PUBLIC_ACTIF=True)
class TableauPublicTests(TestCase):
    """
    §7.3 — page ouverte sans authentification.

    L'essentiel de ces tests porte sur ce qui **ne doit pas** y figurer.
    """

    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = timezone.localdate()
        cls.projet = creer_projet('PAGDC', libelle='Projet PAGDC')
        cls.admin = creer_utilisateur(
            'admin@test.cd', Utilisateur.Role.ADMIN, nom='Chargé du Numérique'
        )
        cls.responsable = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet],
            nom='Jean Référent',
        )
        dossier = creer_dossier(
            cls.projet, cls.admin, 'AON/FSRDC/2026/SECRET',
            intitule='Construction confidentielle du centre de Kinshasa',
            date_expiration=cls.aujourdhui - jours(30),
            date_fin_evaluation=cls.aujourdhui - jours(20),
            responsable=cls.responsable,
            observations='Note interne sensible.',
        )
        creer_soumission(
            dossier, cls.admin, cls.aujourdhui - jours(15),
            date_reaction=cls.aujourdhui - jours(2), issue=Dossier.Issue.REJETE,
            motif_rejet='Motif de rejet interne.',
        )

    def test_accessible_sans_connexion(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertEqual(reponse.status_code, 200)

    @override_settings(TABLEAU_PUBLIC_ACTIF=False)
    def test_desactive_par_defaut(self):
        """Ouvrir cette page demande une décision explicite."""
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertEqual(reponse.status_code, 404)

    def test_aucune_reference_de_dossier(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, 'AON/FSRDC/2026/SECRET')

    def test_aucun_intitule_de_dossier(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, 'Construction confidentielle')

    def test_aucun_nom_de_responsable(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, 'Jean Référent')
        self.assertNotContains(reponse, 'Chargé du Numérique')

    def test_aucune_observation_ni_motif_de_rejet(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, 'Note interne')
        self.assertNotContains(reponse, 'Motif de rejet interne')

    def test_aucune_date_de_dossier(self):
        """Le calendrier interne pourrait être exploité par un soumissionnaire."""
        reponse = self.client.get(reverse('suivi:tableau_public'))
        contenu = reponse.content.decode()
        for date in [
            self.aujourdhui - jours(30),
            self.aujourdhui - jours(20),
            self.aujourdhui - jours(15),
        ]:
            with self.subTest(date=date):
                self.assertNotIn(f'{date:%d/%m/%Y}', contenu)

    def test_aucune_adresse_electronique(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, '@test.cd')

    def test_les_agregats_sont_bien_la(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertEqual(reponse.context['indicateurs'].total, 1)
        self.assertContains(reponse, 'Répartition par projet')
        self.assertContains(reponse, 'PAGDC')

    def test_pas_de_navigation_applicative(self):
        """La page ne doit pas exposer la structure interne de l'application."""
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertNotContains(reponse, reverse('suivi:liste_dossiers'))
        self.assertNotContains(reponse, reverse('comptes:liste_utilisateurs'))

    def test_entetes_de_cache(self):
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertIn('public', reponse['Cache-Control'])
        self.assertEqual(reponse['X-Robots-Tag'], 'noarchive')

    def test_les_dossiers_archives_sont_exclus(self):
        creer_dossier(self.projet, self.admin, 'AO-ARCHIVE', est_archive=True)
        reponse = self.client.get(reverse('suivi:tableau_public'))
        self.assertEqual(reponse.context['indicateurs'].total, 1)
