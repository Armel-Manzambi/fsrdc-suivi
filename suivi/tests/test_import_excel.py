"""
Tests de l'import du classeur Excel (§7.2.7, obligatoires au titre de §10).

Le classeur de test est fabriqué à la volée, à la structure exacte de l'outil
en service (en-têtes en ligne 4, données à partir de la ligne 5), plutôt que
d'embarquer un binaire dans le dépôt : un fichier de test opaque se périme sans
que personne ne s'en aperçoive.
"""

import datetime
import io
import os
import tempfile

import openpyxl
from django.core.management import CommandError, call_command
from django.test import TestCase

from comptes.models import Utilisateur
from comptes.tests.factories import creer_utilisateur
from suivi.management.commands.importer_excel import analyser_historique
from suivi.models import Dossier, Projet, Soumission

ENTETES = [
    'N°', 'Projet', 'Type', "Intitulé de l'offre", 'Référence',
    'Date de publication', "Date d'expiration", "Date de fin d'évaluation",
    "Date d'envoi à la BAD", 'Date de réaction de la BAD', 'Issue BAD',
    'Soum. n°', 'Motif du rejet / observations BAD',
    'Historique des soumissions (automatique)', 'Statut (automatique)',
    'Alerte / détail (automatique)', 'Jours écoulés', 'Observations',
]


def construire_classeur(lignes, projets=(('PAGDC', 'Projet PAGDC'),), utilisateurs=None):
    """
    Fabrique un classeur à la structure de l'outil réel et renvoie son chemin.

    Un vrai fichier plutôt qu'un flux mémoire : c'est ce que la commande reçoit
    en usage réel, et openpyxl s'appuie sur l'extension du nom de fichier.
    """
    classeur = openpyxl.Workbook()

    suivi = classeur.active
    suivi.title = 'Suivi'
    suivi.cell(1, 2).value = 'FSRDC - SUIVI DES APPELS D’OFFRES'
    for colonne, entete in enumerate(ENTETES, start=1):
        suivi.cell(4, colonne).value = entete
    for index, ligne in enumerate(lignes, start=5):
        for colonne, valeur in ligne.items():
            suivi.cell(index, colonne).value = valeur

    listes = classeur.create_sheet('Listes')
    listes.cell(1, 1).value = 'PROJETS'
    for index, (code, libelle) in enumerate(projets, start=2):
        listes.cell(index, 1).value = code
        listes.cell(index, 2).value = libelle

    if utilisateurs is not None:
        feuille = classeur.create_sheet('Utilisateurs')
        for colonne, entete in enumerate(['Login', 'MotDePasse', 'Profil', 'NomComplet'], 1):
            feuille.cell(1, colonne).value = entete
        for index, valeurs in enumerate(utilisateurs, start=2):
            for colonne, valeur in enumerate(valeurs, 1):
                feuille.cell(index, colonne).value = valeur

    fichier = tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False)
    fichier.close()
    classeur.save(fichier.name)
    return fichier.name


class AnalyseHistoriqueTests(TestCase):
    """L'historique des soumissions est archivé en texte libre dans le classeur."""

    def test_cycle_simple(self):
        soumissions, restes = analyser_historique(
            'Soumission n°1 : envoyee le 05/07/2026, rejetee le 23/07/2026 - Motif du rejet.'
        )
        self.assertEqual(restes, [])
        self.assertEqual(len(soumissions), 1)
        self.assertEqual(soumissions[0]['numero'], 1)
        self.assertEqual(soumissions[0]['date_envoi'], datetime.date(2026, 7, 5))
        self.assertEqual(soumissions[0]['date_reaction'], datetime.date(2026, 7, 23))
        self.assertEqual(soumissions[0]['issue'], Dossier.Issue.REJETE)
        self.assertEqual(soumissions[0]['motif_rejet'], 'Motif du rejet.')

    def test_motif_contenant_un_point_virgule(self):
        """Le motif réel du classeur contient un « ; » : il ne doit pas couper l'analyse."""
        soumissions, restes = analyser_historique(
            'Soumission n°1 : envoyee le 05/07/2026, rejetee le 23/07/2026 - '
            'Critères insuffisamment détaillés ; revoir la section III du DAO.'
        )
        self.assertEqual(restes, [])
        self.assertEqual(len(soumissions), 1)
        self.assertIn('section III', soumissions[0]['motif_rejet'])

    def test_plusieurs_cycles(self):
        soumissions, restes = analyser_historique(
            'Soumission n°1 : envoyee le 01/03/2026, rejetee le 15/03/2026 - Premier motif.\n'
            'Soumission n°2 : envoyee le 20/03/2026, rejetee le 02/04/2026 - Second motif.'
        )
        self.assertEqual(restes, [])
        self.assertEqual([s['numero'] for s in soumissions], [1, 2])
        self.assertEqual(soumissions[0]['motif_rejet'], 'Premier motif.')
        self.assertEqual(soumissions[1]['motif_rejet'], 'Second motif.')

    def test_texte_non_reconnu_signale_et_non_perdu(self):
        soumissions, restes = analyser_historique('note manuscrite sans structure')
        self.assertEqual(soumissions, [])
        self.assertEqual(restes, ['note manuscrite sans structure'])

    def test_historique_vide(self):
        self.assertEqual(analyser_historique(None), ([], []))
        self.assertEqual(analyser_historique(''), ([], []))


class ImportExcelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.auteur = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)

    def _classeur(self, lignes, **parametres):
        chemin = construire_classeur(lignes, **parametres)
        self.addCleanup(os.unlink, chemin)
        return chemin

    def _importer(self, lignes, **options):
        sortie = io.StringIO()
        chemin = self._classeur(lignes, **options.pop('classeur', {}))
        call_command(
            'importer_excel', chemin, auteur='admin@test.cd', stdout=sortie, **options
        )
        return sortie.getvalue()

    def test_import_nominal(self):
        self._importer([{
            2: 'PAGDC', 3: "Appel d'offres", 4: 'Acquisition de matériel',
            5: 'AON/2026/001', 6: datetime.datetime(2026, 6, 1),
            7: datetime.datetime(2026, 7, 1),
        }])
        dossier = Dossier.objects.get(reference='AON/2026/001')
        self.assertEqual(dossier.projet.code, 'PAGDC')
        self.assertEqual(dossier.type, Dossier.Type.APPEL_OFFRES)
        self.assertEqual(dossier.date_publication, datetime.date(2026, 6, 1))
        self.assertEqual(dossier.auteur, self.auteur)

    def test_simulation_n_ecrit_rien(self):
        sortie = self._importer(
            [{2: 'PAGDC', 3: 'AMI', 4: 'Sélection cabinet', 5: 'AMI/2026/001'}],
            simulation=True,
        )
        self.assertIn('SIMULATION', sortie)
        self.assertEqual(Dossier.objects.count(), 0)
        self.assertEqual(Projet.objects.count(), 0)

    def test_soumission_courante_importee(self):
        self._importer([{
            2: 'PAGDC', 3: "Appel d'offres", 4: 'Travaux', 5: 'AON/2026/002',
            9: datetime.datetime(2026, 7, 10), 10: datetime.datetime(2026, 7, 20),
            11: 'Validée', 12: 1,
        }])
        soumission = Soumission.objects.get(dossier__reference='AON/2026/002')
        self.assertEqual(soumission.numero, 1)
        self.assertEqual(soumission.issue, Dossier.Issue.VALIDE)
        self.assertEqual(soumission.delai_reaction, 10)

    def test_historique_reconstitue_en_soumissions(self):
        self._importer([{
            2: 'PAGDC', 3: "Appel d'offres", 4: 'Réhabilitation', 5: 'AON/2026/003',
            9: datetime.datetime(2026, 8, 4), 12: 2,
            13: '', 14: 'Soumission n°1 : envoyee le 05/07/2026, rejetee le 23/07/2026 - '
                       'Critères insuffisants ; revoir la section III.',
        }])
        soumissions = list(
            Soumission.objects.filter(dossier__reference='AON/2026/003').order_by('numero')
        )
        self.assertEqual([s.numero for s in soumissions], [1, 2])
        self.assertEqual(soumissions[0].issue, Dossier.Issue.REJETE)
        self.assertIn('section III', soumissions[0].motif_rejet)
        self.assertIsNone(soumissions[1].date_reaction)

    def test_ligne_sans_reference_rejetee(self):
        sortie = self._importer([{2: 'PAGDC', 3: 'AMI', 4: 'Sans référence'}])
        self.assertIn('référence absente', sortie)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_projet_inconnu_rejete(self):
        sortie = self._importer([{
            2: 'INCONNU', 3: 'AMI', 4: 'Hors projet', 5: 'AMI/2026/009',
        }])
        self.assertIn('absent de la feuille', sortie)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_type_non_reconnu_rejete(self):
        sortie = self._importer([{
            2: 'PAGDC', 3: 'Type fantaisiste', 4: 'Intitulé', 5: 'AON/2026/010',
        }])
        self.assertIn('non reconnu', sortie)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_date_illisible_rejetee(self):
        sortie = self._importer([{
            2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/011', 6: 'la semaine derniere',
        }])
        self.assertIn('date illisible', sortie)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_expiration_anterieure_a_la_publication_rejetee(self):
        sortie = self._importer([{
            2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/012',
            6: datetime.datetime(2026, 7, 1), 7: datetime.datetime(2026, 6, 1),
        }])
        self.assertIn('antérieure', sortie)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_une_ligne_rejetee_n_empeche_pas_les_autres(self):
        sortie = self._importer([
            {2: 'PAGDC', 3: 'AMI', 4: 'Correcte', 5: 'AMI/2026/013'},
            {2: 'INCONNU', 3: 'AMI', 4: 'Fautive', 5: 'AMI/2026/014'},
        ])
        self.assertEqual(Dossier.objects.count(), 1)
        self.assertIn('1 ligne(s) rejetée(s)', sortie)

    def test_doublon_signale_et_ignore(self):
        ligne = {2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/015'}
        self._importer([ligne])
        sortie = self._importer([ligne])
        self.assertIn('déjà présent', sortie)
        self.assertEqual(Dossier.objects.filter(reference='AMI/2026/015').count(), 1)

    def test_lignes_vides_ignorees_sans_rejet(self):
        sortie = self._importer([
            {2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/016'},
            {},
            {},
        ])
        self.assertIn('Aucune ligne rejetée', sortie)
        self.assertEqual(Dossier.objects.count(), 1)

    def test_historique_non_reconnu_conserve_dans_les_observations(self):
        sortie = self._importer([{
            2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/017',
            14: 'note libre non structurée',
        }])
        self.assertIn('non reconnus', sortie)
        dossier = Dossier.objects.get(reference='AMI/2026/017')
        self.assertIn('note libre non structurée', dossier.observations)

    def test_auteur_inexistant_refuse(self):
        chemin = self._classeur([{2: 'PAGDC', 3: 'AMI', 4: 'X', 5: 'AMI/2026/018'}])
        with self.assertRaises(CommandError):
            call_command('importer_excel', chemin, auteur='inconnu@test.cd', stdout=io.StringIO())

    def test_fichier_introuvable_refuse(self):
        with self.assertRaises(CommandError) as contexte:
            call_command(
                'importer_excel', 'classeur-qui-nexiste-pas.xlsx',
                auteur='admin@test.cd', stdout=io.StringIO(),
            )
        self.assertIn('introuvable', str(contexte.exception))

    def test_import_des_comptes_sans_mot_de_passe(self):
        """Les mots de passe du classeur sont en clair : ils ne doivent jamais être repris."""
        self._importer(
            [{2: 'PAGDC', 3: 'AMI', 4: 'Intitulé', 5: 'AMI/2026/019'}],
            importer_comptes=True,
            classeur={'utilisateurs': [
                ('gerfi', 'motdepasse123', 'TOUS', 'Assistant passation'),
                ('pagdc', 'secret', 'PAGDC', 'Chargé de projet PAGDC'),
                ('bizarre', 'x', 'PROFIL_INCONNU', 'Inconnu'),
            ]},
        )
        coordination = Utilisateur.objects.get(email='gerfi@fondsocial.cd')
        self.assertEqual(coordination.role, Utilisateur.Role.COORDINATION)
        self.assertFalse(coordination.has_usable_password())

        referent = Utilisateur.objects.get(email='pagdc@fondsocial.cd')
        self.assertEqual(referent.role, Utilisateur.Role.PROJET)
        self.assertEqual(
            list(referent.projets_attribues.values_list('projet__code', flat=True)), ['PAGDC']
        )

        self.assertFalse(Utilisateur.objects.filter(email='bizarre@fondsocial.cd').exists())

    def test_feuille_suivi_absente_refusee(self):
        classeur = openpyxl.Workbook()
        classeur.active.title = 'Autre chose'
        fichier = tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False)
        fichier.close()
        classeur.save(fichier.name)
        self.addCleanup(os.unlink, fichier.name)

        with self.assertRaises(CommandError) as contexte:
            call_command('importer_excel', fichier.name, auteur='admin@test.cd', stdout=io.StringIO())
        self.assertIn('Suivi', str(contexte.exception))
