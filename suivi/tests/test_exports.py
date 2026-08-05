"""
Tests des exports Excel et PDF (§7.1).

Le point critique est la **portée** : un export ne doit jamais contenir ce que
l'écran correspondant n'affiche pas. Les fichiers produits sont réellement
générés puis relus, pas seulement demandés.
"""

import datetime
import io

import openpyxl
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
from suivi import exports, selecteurs
from suivi.indicateurs import calculer_indicateurs
from suivi.models import Dossier


def jours(n):
    return datetime.timedelta(days=n)


class BaseExports(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = timezone.localdate()
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'referent@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )

        creer_dossier(
            cls.pagdc, cls.admin, 'AO-PAGDC-1', intitule='Construction école',
            date_publication=cls.aujourdhui - jours(40),
            date_expiration=cls.aujourdhui - jours(10),
            responsable=cls.referent,
        )
        valide = creer_dossier(
            cls.pagdc, cls.admin, 'AO-PAGDC-2', intitule='Fourniture matériel',
            date_expiration=cls.aujourdhui - jours(60),
            date_fin_evaluation=cls.aujourdhui - jours(50),
        )
        creer_soumission(
            valide, cls.admin, cls.aujourdhui - jours(45),
            date_reaction=cls.aujourdhui - jours(30), issue=Dossier.Issue.VALIDE,
        )
        creer_dossier(cls.axis, cls.admin, 'AO-AXIS-1', intitule='Audit externe')

    def _dossiers(self, utilisateur, filtres=None):
        return selecteurs.decorer_statuts(
            selecteurs.dossiers_filtres(utilisateur, filtres or {})
        )


class ExportExcelTests(BaseExports):
    def _lire(self, contenu):
        classeur = openpyxl.load_workbook(io.BytesIO(contenu))
        return classeur

    def test_le_classeur_contient_les_dossiers(self):
        contenu = exports.exporter_dossiers_excel(self._dossiers(self.admin))
        feuille = self._lire(contenu)['Dossiers']
        textes = {
            str(feuille.cell(ligne, 1).value)
            for ligne in range(1, feuille.max_row + 1)
        }
        self.assertIn('AO-PAGDC-1', textes)
        self.assertIn('AO-AXIS-1', textes)

    def test_l_export_respecte_la_portee(self):
        """Un référent ne doit pas exporter les dossiers d'un autre projet."""
        contenu = exports.exporter_dossiers_excel(self._dossiers(self.referent))
        feuille = self._lire(contenu)['Dossiers']
        textes = {
            str(feuille.cell(ligne, 1).value)
            for ligne in range(1, feuille.max_row + 1)
        }
        self.assertIn('AO-PAGDC-1', textes)
        self.assertNotIn('AO-AXIS-1', textes)

    def test_les_dates_sont_de_vraies_dates(self):
        """Une date en texte ne serait ni triable ni filtrable dans Excel."""
        contenu = exports.exporter_dossiers_excel(self._dossiers(self.admin))
        feuille = self._lire(contenu)['Dossiers']
        trouvee = False
        for ligne in range(6, feuille.max_row + 1):
            valeur = feuille.cell(ligne, 6).value  # colonne « Expiration »
            if valeur is not None:
                self.assertIsInstance(valeur, datetime.datetime)
                trouvee = True
        self.assertTrue(trouvee, 'aucune date exportée')

    def test_le_statut_calcule_figure_dans_l_export(self):
        contenu = exports.exporter_dossiers_excel(self._dossiers(self.admin))
        feuille = self._lire(contenu)['Dossiers']
        statuts = {
            feuille.cell(ligne, 7).value for ligne in range(6, feuille.max_row + 1)
        }
        self.assertIn('À évaluer', statuts)
        self.assertIn('Validé par le bailleur', statuts)

    def test_liste_vide_produit_un_classeur_valide(self):
        contenu = exports.exporter_dossiers_excel([])
        self.assertEqual(self._lire(contenu)['Dossiers']['A1'].value[:5], 'FSRDC')

    def test_classeur_du_tableau_de_bord(self):
        dossiers = (
            permissions.dossiers_visibles(self.admin)
            .select_related('projet').prefetch_related('soumissions')
        )
        classeur = self._lire(
            exports.exporter_tableau_de_bord_excel(calculer_indicateurs(dossiers))
        )
        self.assertEqual(
            classeur.sheetnames,
            ['Indicateurs', 'Répartition par statut', 'Répartition par projet'],
        )
        self.assertEqual(classeur['Indicateurs']['B4'].value, 3)


class ExportPdfTests(BaseExports):
    def test_le_pdf_est_bien_forme(self):
        contenu = exports.exporter_dossiers_pdf(self._dossiers(self.admin))
        self.assertTrue(contenu.startswith(b'%PDF-'))
        self.assertIn(b'%%EOF', contenu[-1024:])
        self.assertGreater(len(contenu), 1000)

    def test_le_pdf_du_tableau_de_bord_est_bien_forme(self):
        dossiers = (
            permissions.dossiers_visibles(self.admin)
            .select_related('projet').prefetch_related('soumissions')
        )
        contenu = exports.exporter_tableau_de_bord_pdf(calculer_indicateurs(dossiers))
        self.assertTrue(contenu.startswith(b'%PDF-'))
        self.assertGreater(len(contenu), 1000)

    def test_liste_vide_produit_un_pdf_valide(self):
        contenu = exports.exporter_dossiers_pdf([])
        self.assertTrue(contenu.startswith(b'%PDF-'))


class VuesExportTests(BaseExports):
    def test_export_excel_de_la_liste(self):
        self.client.force_login(self.admin)
        reponse = self.client.get(reverse('suivi:exporter_dossiers', args=['excel']))
        self.assertEqual(reponse.status_code, 200)
        self.assertIn('spreadsheetml', reponse['Content-Type'])
        self.assertIn('attachment', reponse['Content-Disposition'])
        self.assertIn('.xlsx', reponse['Content-Disposition'])

    def test_export_pdf_de_la_liste(self):
        self.client.force_login(self.admin)
        reponse = self.client.get(reverse('suivi:exporter_dossiers', args=['pdf']))
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse['Content-Type'], 'application/pdf')
        self.assertTrue(reponse.content.startswith(b'%PDF-'))

    def test_l_export_reprend_les_filtres_de_la_liste(self):
        self.client.force_login(self.admin)
        reponse = self.client.get(
            reverse('suivi:exporter_dossiers', args=['excel']), {'projet': self.axis.pk}
        )
        feuille = openpyxl.load_workbook(io.BytesIO(reponse.content))['Dossiers']
        references = {
            feuille.cell(ligne, 1).value for ligne in range(6, feuille.max_row + 1)
        }
        self.assertEqual(references, {'AO-AXIS-1'})

    def test_l_export_respecte_la_portee_meme_avec_un_filtre_force(self):
        """Filtrer sur un projet hors portée ne doit rien révéler."""
        self.client.force_login(self.referent)
        reponse = self.client.get(
            reverse('suivi:exporter_dossiers', args=['excel']), {'projet': self.axis.pk}
        )
        feuille = openpyxl.load_workbook(io.BytesIO(reponse.content))['Dossiers']
        references = {
            feuille.cell(ligne, 1).value
            for ligne in range(6, feuille.max_row + 1)
            if feuille.cell(ligne, 1).value
        }
        self.assertNotIn('AO-AXIS-1', references)

    def test_export_du_tableau_de_bord(self):
        self.client.force_login(self.admin)
        for format_export, type_attendu in [('excel', 'spreadsheetml'), ('pdf', 'application/pdf')]:
            with self.subTest(format=format_export):
                reponse = self.client.get(
                    reverse('suivi:exporter_tableau_de_bord', args=[format_export])
                )
                self.assertEqual(reponse.status_code, 200)
                self.assertIn(type_attendu, reponse['Content-Type'])

    def test_format_inconnu_introuvable(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/dossiers/export/csv/').status_code, 404)

    def test_export_refuse_sans_connexion(self):
        reponse = self.client.get(reverse('suivi:exporter_dossiers', args=['excel']))
        self.assertEqual(reponse.status_code, 302)
        self.assertIn('connexion', reponse['Location'])

    def test_le_lecteur_peut_exporter(self):
        """§3 : le rôle LECTEUR a explicitement droit à la lecture et à l'export."""
        lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[self.pagdc]
        )
        self.client.force_login(lecteur)
        reponse = self.client.get(reverse('suivi:exporter_dossiers', args=['excel']))
        self.assertEqual(reponse.status_code, 200)
