"""
Tests des pièces jointes (§7.2.4).

Le point critique est le **contrôle d'accès au téléchargement** : les fichiers
ne sont jamais servis directement depuis MEDIA_ROOT, sans quoi une URL devinée
donnerait accès à un rapport d'évaluation sans aucune vérification.
"""

import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from comptes.models import Utilisateur
from comptes.tests.factories import creer_dossier, creer_projet, creer_utilisateur
from suivi.models import EvenementDossier, PieceJointe

# En-tête minimal d'un vrai PDF : le contrôle porte sur le type déclaré et
# l'extension, mais un contenu plausible évite de tester sur du vide.
PDF = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'

MEDIA_TEMPORAIRE = tempfile.mkdtemp(prefix='fsrdc-test-media-')


@override_settings(MEDIA_ROOT=MEDIA_TEMPORAIRE, PIECES_JOINTES_TAILLE_MAX_MO=1)
class BasePiecesJointes(TestCase):
    """Les fichiers déposés vont dans un dossier temporaire, effacé à la fin."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(MEDIA_TEMPORAIRE, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'referent@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.pagdc]
        )
        cls.dossier = creer_dossier(cls.pagdc, cls.admin, 'AO-1')
        cls.dossier_axis = creer_dossier(cls.axis, cls.admin, 'AO-AXIS')

    def _deposer(self, dossier=None, nom='rapport.pdf', contenu=PDF,
                 type_mime='application/pdf'):
        dossier = dossier or self.dossier
        return self.client.post(
            reverse('suivi:ajouter_piece_jointe', args=[dossier.pk]),
            {'fichier': SimpleUploadedFile(nom, contenu, content_type=type_mime)},
        )


class DepotTests(BasePiecesJointes):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_depot_nominal(self):
        reponse = self._deposer()
        self.assertEqual(reponse.status_code, 302)

        piece = PieceJointe.objects.get()
        self.assertEqual(piece.dossier, self.dossier)
        self.assertEqual(piece.auteur, self.admin)
        self.assertEqual(piece.type_mime, 'application/pdf')
        self.assertEqual(piece.taille, len(PDF))
        self.assertTrue(piece.nom_fichier.endswith('.pdf'))

    def test_depot_journalise(self):
        self._deposer()
        evenement = self.dossier.evenements.get(
            type_evenement=EvenementDossier.TypeEvenement.PIECE_JOINTE_AJOUTEE
        )
        self.assertIn('rapport.pdf', evenement.valeurs_apres['nom_fichier'])

    def test_extension_refusee(self):
        reponse = self._deposer(
            nom='script.exe', contenu=b'MZ', type_mime='application/octet-stream'
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'ne sont pas acceptés')
        self.assertEqual(PieceJointe.objects.count(), 0)

    def test_type_mime_incoherent_refuse(self):
        """Extension autorisée mais type déclaré non : les deux doivent concorder."""
        reponse = self._deposer(
            nom='piege.pdf', contenu=b'MZ', type_mime='application/x-msdownload'
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(PieceJointe.objects.count(), 0)

    def test_fichier_trop_gros_refuse(self):
        reponse = self._deposer(contenu=b'x' * (2 * 1024 * 1024))
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'taille maximale')
        self.assertEqual(PieceJointe.objects.count(), 0)

    def test_fichier_vide_refuse(self):
        reponse = self._deposer(contenu=b'')
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(PieceJointe.objects.count(), 0)

    def test_formats_bureautiques_acceptes(self):
        formats = [
            ('avis.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
            ('tableau.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('photo.png', 'image/png'),
            ('scan.jpg', 'image/jpeg'),
        ]
        for nom, type_mime in formats:
            with self.subTest(fichier=nom):
                reponse = self._deposer(nom=nom, contenu=b'contenu', type_mime=type_mime)
                self.assertEqual(reponse.status_code, 302)


class ControleAccesTests(BasePiecesJointes):
    """Le point le plus sensible de cette fonctionnalité."""

    def setUp(self):
        self.client.force_login(self.admin)
        self._deposer(self.dossier)
        self._deposer(self.dossier_axis, nom='confidentiel.pdf')
        self.piece_pagdc = PieceJointe.objects.get(dossier=self.dossier)
        self.piece_axis = PieceJointe.objects.get(dossier=self.dossier_axis)

    def test_telechargement_dans_la_portee(self):
        self.client.force_login(self.referent)
        reponse = self.client.get(
            reverse('suivi:telecharger_piece_jointe', args=[self.piece_pagdc.pk])
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertIn('attachment', reponse['Content-Disposition'])
        self.assertEqual(b''.join(reponse.streaming_content), PDF)

    def test_telechargement_hors_portee_introuvable(self):
        """404 et non 403 : ne pas révéler l'existence du fichier."""
        self.client.force_login(self.referent)
        reponse = self.client.get(
            reverse('suivi:telecharger_piece_jointe', args=[self.piece_axis.pk])
        )
        self.assertEqual(reponse.status_code, 404)

    def test_telechargement_refuse_sans_connexion(self):
        self.client.logout()
        reponse = self.client.get(
            reverse('suivi:telecharger_piece_jointe', args=[self.piece_pagdc.pk])
        )
        self.assertEqual(reponse.status_code, 302)
        self.assertIn('connexion', reponse['Location'])

    def test_le_lecteur_peut_telecharger(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.get(
            reverse('suivi:telecharger_piece_jointe', args=[self.piece_pagdc.pk])
        )
        self.assertEqual(reponse.status_code, 200)

    def test_le_lecteur_ne_peut_pas_deposer(self):
        self.client.force_login(self.lecteur)
        reponse = self._deposer()
        self.assertEqual(reponse.status_code, 403)

    def test_le_lecteur_ne_peut_pas_supprimer(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.post(
            reverse('suivi:supprimer_piece_jointe', args=[self.piece_pagdc.pk])
        )
        self.assertEqual(reponse.status_code, 403)
        self.assertTrue(PieceJointe.objects.filter(pk=self.piece_pagdc.pk).exists())

    def test_suppression_hors_portee_introuvable(self):
        self.client.force_login(self.referent)
        reponse = self.client.post(
            reverse('suivi:supprimer_piece_jointe', args=[self.piece_axis.pk])
        )
        self.assertEqual(reponse.status_code, 404)
        self.assertTrue(PieceJointe.objects.filter(pk=self.piece_axis.pk).exists())

    def test_fichier_absent_du_disque_message_clair(self):
        """Une pièce référencée mais absente ne doit pas produire une erreur 500."""
        self.piece_pagdc.fichier.storage.delete(self.piece_pagdc.fichier.name)
        reponse = self.client.get(
            reverse('suivi:telecharger_piece_jointe', args=[self.piece_pagdc.pk]),
            follow=True,
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'introuvable sur le serveur')


class SuppressionTests(BasePiecesJointes):
    def setUp(self):
        self.client.force_login(self.admin)
        self._deposer()
        self.piece = PieceJointe.objects.get()

    def test_suppression_efface_la_ligne_et_le_fichier(self):
        chemin = self.piece.fichier.name
        stockage = self.piece.fichier.storage

        reponse = self.client.post(
            reverse('suivi:supprimer_piece_jointe', args=[self.piece.pk])
        )

        self.assertEqual(reponse.status_code, 302)
        self.assertEqual(PieceJointe.objects.count(), 0)
        # Laisser le fichier sur le disque ferait grossir le stockage sans fin.
        self.assertFalse(stockage.exists(chemin))

    def test_suppression_journalisee(self):
        self.client.post(reverse('suivi:supprimer_piece_jointe', args=[self.piece.pk]))
        evenement = self.dossier.evenements.get(
            type_evenement=EvenementDossier.TypeEvenement.PIECE_JOINTE_SUPPRIMEE
        )
        self.assertIn('rapport.pdf', evenement.valeurs_avant['nom_fichier'])

    def test_la_fiche_liste_les_pieces_jointes(self):
        reponse = self.client.get(reverse('suivi:detail_dossier', args=[self.dossier.pk]))
        self.assertContains(reponse, 'rapport')
        self.assertContains(
            reponse, reverse('suivi:telecharger_piece_jointe', args=[self.piece.pk])
        )


class AucuneRouteMediaTests(TestCase):
    """
    Aucune route ne dessert MEDIA_URL, pas même en développement.

    Django propose `static(MEDIA_URL, ...)` en mode DEBUG, mais cette route sert
    les fichiers **sans aucune vérification** : n'importe qui devinant une URL
    téléchargerait un rapport d'évaluation. L'écart avec la production serait
    d'autant plus trompeur que tout le reste de l'application contrôle la portée.
    """

    def test_media_url_n_est_pas_desservie(self):
        from django.conf import settings
        from django.urls import Resolver404, resolve

        chemin = f'{settings.MEDIA_URL}dossiers/PAGDC/1/rapport.pdf'
        with self.assertRaises(Resolver404):
            resolve(chemin)

    @override_settings(DEBUG=True)
    def test_toujours_pas_desservie_en_developpement(self):
        from django.conf import settings
        from django.urls import Resolver404, resolve

        with self.assertRaises(Resolver404):
            resolve(f'{settings.MEDIA_URL}dossiers/PAGDC/1/rapport.pdf')

    def test_le_telechargement_controle_reste_la_seule_voie(self):
        from django.urls import reverse

        # La route existe bien, elle, et exige une session (voir
        # test_pieces_jointes.py pour le contrôle de portée complet).
        reponse = self.client.get(reverse('suivi:telecharger_piece_jointe', args=[1]))
        self.assertEqual(reponse.status_code, 302)
        self.assertIn('connexion', reponse['Location'])
