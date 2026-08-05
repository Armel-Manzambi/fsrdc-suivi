"""
Tests de la saisie guidée pas à pas (§7.1).

Point de sûreté vérifié ici : chaque étape ne valide que ses propres champs,
mais la création finale rejoue le **formulaire complet**. Les contrôles croisés
de §7.1 s'appliquent donc même si l'utilisateur revient en arrière ou manipule
les données de session.
"""

import datetime

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comptes.models import Utilisateur
from comptes.tests.factories import creer_dossier, creer_projet, creer_utilisateur
from suivi.models import Dossier
from suivi.saisie_guidee import CLE_SESSION


def jours(n):
    return datetime.timedelta(days=n)


class ParcoursGuideTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.pagdc]
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.aujourdhui = timezone.localdate()

    def _url(self, etape):
        return reverse('suivi:creer_dossier_guide', args=[etape])

    def _parcours_complet(self, **surcharges):
        """Déroule les quatre étapes avec des valeurs valides."""
        donnees = {
            'projet': {'projet': self.pagdc.pk, 'type': Dossier.Type.APPEL_OFFRES},
            'identification': {'reference': 'AON/2026/001', 'intitule': 'Construction école'},
            'dates': {
                'date_publication': (self.aujourdhui - jours(10)).isoformat(),
                'date_expiration': (self.aujourdhui + jours(20)).isoformat(),
            },
            'suivi': {'responsable': self.referent.pk, 'observations': 'Dossier prioritaire.'},
        }
        for etape, valeurs in donnees.items():
            valeurs.update(surcharges.get(etape, {}))
            reponse = self.client.post(self._url(etape), valeurs)
            if reponse.status_code != 302:
                return etape, reponse
        return None, None

    def test_le_parcours_commence_a_la_premiere_etape(self):
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_debut'))
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.context['etape'], 'projet')
        self.assertEqual(reponse.context['numero'], 1)

    def test_chaque_etape_mene_a_la_suivante(self):
        enchainements = [
            ('projet', {'projet': self.pagdc.pk, 'type': Dossier.Type.AMI}, 'identification'),
            ('identification', {'reference': 'A/1', 'intitule': 'Un intitulé'}, 'dates'),
            ('dates', {}, 'suivi'),
        ]
        for etape, valeurs, attendue in enchainements:
            with self.subTest(etape=etape):
                reponse = self.client.post(self._url(etape), valeurs)
                self.assertRedirects(reponse, self._url(attendue))

    def test_la_derniere_etape_mene_au_recapitulatif(self):
        self._parcours_complet()
        reponse = self.client.post(
            self._url('suivi'), {'responsable': '', 'observations': ''}
        )
        self.assertRedirects(reponse, reverse('suivi:creer_dossier_guide_recapitulatif'))

    def test_creation_au_bout_du_parcours(self):
        etape, reponse = self._parcours_complet()
        self.assertIsNone(etape, f'étape {etape} refusée : {reponse}')

        recapitulatif = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertTrue(recapitulatif.context['valide'])

        creation = self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertEqual(creation.status_code, 302)

        dossier = Dossier.objects.get(reference='AON/2026/001')
        self.assertEqual(dossier.projet, self.pagdc)
        self.assertEqual(dossier.intitule, 'Construction école')
        self.assertEqual(dossier.responsable, self.referent)
        self.assertEqual(dossier.auteur, self.admin)
        self.assertEqual(dossier.observations, 'Dossier prioritaire.')

    def test_la_creation_est_journalisee(self):
        self._parcours_complet()
        self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        dossier = Dossier.objects.get(reference='AON/2026/001')
        self.assertEqual(dossier.evenements.count(), 1)

    def test_la_session_est_videe_apres_creation(self):
        self._parcours_complet()
        self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertNotIn(CLE_SESSION, self.client.session)

    def test_on_peut_revenir_en_arriere_et_corriger(self):
        self._parcours_complet()
        self.client.post(
            self._url('identification'),
            {'reference': 'AON/2026/999', 'intitule': 'Intitulé corrigé'},
        )
        self.client.post(self._url('dates'), {
            'date_publication': (self.aujourdhui - jours(10)).isoformat(),
            'date_expiration': (self.aujourdhui + jours(20)).isoformat(),
        })
        self.client.post(self._url('suivi'), {'responsable': '', 'observations': ''})
        self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))

        self.assertTrue(Dossier.objects.filter(reference='AON/2026/999').exists())
        self.assertFalse(Dossier.objects.filter(reference='AON/2026/001').exists())

    def test_les_valeurs_deja_saisies_sont_reproposees(self):
        self.client.post(
            self._url('projet'), {'projet': self.pagdc.pk, 'type': Dossier.Type.AMI}
        )
        self.client.post(
            self._url('identification'), {'reference': 'A/1', 'intitule': 'Un intitulé'}
        )
        reponse = self.client.get(self._url('identification'))
        self.assertEqual(reponse.context['formulaire'].initial['reference'], 'A/1')


class ControlesDuParcoursTests(ParcoursGuideTests):
    """Les contrôles de §7.1 doivent tenir jusqu'à la création."""

    def test_expiration_avant_publication_bloque_la_creation(self):
        self._parcours_complet(dates={
            'date_publication': self.aujourdhui.isoformat(),
            'date_expiration': (self.aujourdhui - jours(5)).isoformat(),
        })
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))

        self.assertFalse(reponse.context['valide'])
        self.assertContains(reponse, 'postérieure à la date de publication')
        # L'erreur renvoie vers l'étape où le champ se saisit.
        self.assertContains(reponse, self._url('dates'))

        self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertEqual(Dossier.objects.count(), 0)

    def test_reference_deja_utilisee_bloque_la_creation(self):
        creer_dossier(self.pagdc, self.admin, 'AON/2026/001')
        self._parcours_complet()

        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertFalse(reponse.context['valide'])
        self.assertContains(reponse, 'déjà utilisée')
        self.assertContains(reponse, self._url('identification'))

    def test_date_aberrante_bloque_la_creation(self):
        self._parcours_complet(dates={
            'date_publication': '1998-01-01',
            'date_expiration': (self.aujourdhui + jours(20)).isoformat(),
        })
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertFalse(reponse.context['valide'])
        self.assertContains(reponse, 'Cette date semble erronée')

    def test_un_projet_hors_portee_est_refuse(self):
        """Le choix de projet reste borné par la portée, comme ailleurs (§3)."""
        self.client.force_login(self.referent)
        reponse = self.client.post(
            self._url('projet'), {'projet': self.axis.pk, 'type': Dossier.Type.AMI}
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertNotIn(CLE_SESSION, self.client.session)

    def test_session_trafiquee_rejouee_par_le_formulaire_complet(self):
        """
        Écrire directement en session ne doit pas contourner les contrôles.

        Le référent parcourt l'assistant sur son projet, puis la session est
        modifiée pour désigner un projet hors de sa portée : la validation
        finale, qui rejoue le formulaire complet, doit le refuser.
        """
        self.client.force_login(self.referent)
        self._parcours_complet()

        session = self.client.session
        session[CLE_SESSION]['projet'] = self.axis.pk
        session.save()

        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(reponse.context['valide'])

        self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertEqual(Dossier.objects.count(), 0)


class AccesEtEtatDuParcoursTests(ParcoursGuideTests):
    def test_etape_inconnue_introuvable(self):
        self.assertEqual(self.client.get('/dossiers/assistant/inventee/').status_code, 404)

    def test_acces_direct_a_une_etape_tardive_renvoie_au_debut(self):
        """Sinon le formulaire final serait incomplet et le message incompréhensible."""
        reponse = self.client.get(self._url('suivi'))
        self.assertRedirects(reponse, self._url('projet'))

    def test_recapitulatif_sans_parcours_renvoie_au_debut(self):
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertRedirects(reponse, self._url('projet'))

    def test_abandon_vide_la_session(self):
        self._parcours_complet()
        reponse = self.client.get(reverse('suivi:abandonner_saisie_guidee'))
        self.assertRedirects(reponse, reverse('suivi:liste_dossiers'))
        self.assertNotIn(CLE_SESSION, self.client.session)

    def test_le_lecteur_ne_peut_pas_utiliser_l_assistant(self):
        self.client.force_login(self.lecteur)
        self.assertEqual(
            self.client.get(reverse('suivi:creer_dossier_guide_debut')).status_code, 403
        )

    def test_le_lecteur_ne_peut_pas_creer_au_recapitulatif(self):
        self._parcours_complet()
        self.client.force_login(self.lecteur)
        reponse = self.client.post(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertEqual(reponse.status_code, 403)
        self.assertEqual(Dossier.objects.count(), 0)

    def test_le_formulaire_complet_reste_accessible(self):
        """L'assistant s'ajoute au formulaire unique, il ne le remplace pas."""
        reponse = self.client.get(reverse('suivi:creer_dossier'))
        self.assertEqual(reponse.status_code, 200)

    def test_le_fil_d_etapes_situe_l_utilisateur(self):
        reponse = self.client.get(self._url('dates'), follow=True)
        self.assertContains(reponse, 'fil-etapes')


class RecapitulatifLisibleTests(ParcoursGuideTests):
    """Le récapitulatif doit se lire comme la fiche, pas comme un dump technique."""

    def test_le_type_est_affiche_sous_son_libelle(self):
        self._parcours_complet()
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertContains(reponse, "Appel d&#x27;offres")
        self.assertNotContains(reponse, 'APPEL_OFFRES')

    def test_les_absences_sont_expliquees_et_non_laissees_vides(self):
        self._parcours_complet(
            dates={'date_publication': '', 'date_expiration': ''},
            suivi={'responsable': '', 'observations': ''},
        )
        reponse = self.client.get(reverse('suivi:creer_dossier_guide_recapitulatif'))
        self.assertContains(reponse, 'le dossier restera')
        self.assertContains(reponse, 'destinataires par défaut')
