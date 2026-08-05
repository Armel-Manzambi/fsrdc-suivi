"""
Tests de la synchronisation avec le site institutionnel.

L'API du site est **simulée** : les tests ne doivent dépendre ni du réseau ni
du contenu réel du site, qui change tous les jours. Les enregistrements
d'exemple reproduisent la forme réelle de l'API, relevée le 05/08/2026.
"""

import datetime
import io
import json
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from comptes.models import Utilisateur
from comptes.tests.factories import creer_projet, creer_utilisateur
from suivi import site_public
from suivi.models import Dossier, OffreDetectee

OFFRE_EMPLOI = {
    'id': '9b431d95-4df3-420f-b50f-b5a6a28e416e',
    'title_fr': 'Chef/fe Comptable, CTA-FSRDC',
    'title_en': 'Chief Accountant',
    'description_fr': 'La République Démocratique du Congo a reçu de la BAD un prêt…',
    'location': 'Kinshasa, République Démocratique du Congo',
    'job_type': 'consultant-individuel',
    'status': 'published',
    'published_at': '2026-07-27T16:27:27.942Z',
    'deadline': '2026-08-10T14:00:00.000Z',
    'attached_files': ['job-documents/ami_recrutement.pdf'],
}

APPEL_OFFRES = {
    'id': '019061c0-ef51-4168-958c-a476c51efbb6',
    'title_fr': 'Réhabilitation de 1400 ha de périmètres irrigués',
    'description_fr': 'Travaux dans le Kongo Central.',
    'category_fr': 'Travaux',
    'location': 'Kongo Central',
    'status': 'published',
    'published_at': '2026-07-24T21:46:58.519Z',
    'deadline': '2026-09-10T14:00:00.000Z',
}


def reponses(emplois=None, appels=None):
    """Simule les deux appels d'API, dans l'ordre où le module les effectue."""
    return [
        json.dumps(emplois if emplois is not None else [OFFRE_EMPLOI]).encode(),
        json.dumps(appels if appels is not None else [APPEL_OFFRES]).encode(),
    ]


class ApiSimulee:
    """Remplace urlopen : renvoie des charges utiles préparées, et note les URL."""

    def __init__(self, charges):
        self.charges = list(charges)
        self.urls = []

    def __call__(self, requete, timeout=None):
        self.urls.append(requete.full_url if hasattr(requete, 'full_url') else requete)
        contenu = self.charges.pop(0)
        flux = io.BytesIO(contenu)
        flux.__enter__ = lambda: flux
        flux.__exit__ = lambda *args: None
        return flux


def synchroniser_avec(charges):
    api = ApiSimulee(charges)
    with mock.patch('suivi.site_public.urllib.request.urlopen', api):
        resultats = site_public.synchroniser()
    return resultats, api


class ConversionDesDatesTests(TestCase):
    """Le fuseau est la source d'erreur la plus discrète de cette fonctionnalité."""

    def test_horodatage_utc_converti_a_kinshasa(self):
        self.assertEqual(
            site_public._date_locale('2026-08-10T14:00:00.000Z'),
            datetime.date(2026, 8, 10),
        )

    def test_echeance_en_soiree_ne_decale_pas_le_jour(self):
        """23h30 UTC = 00h30 le lendemain à Kinshasa (UTC+1)."""
        self.assertEqual(
            site_public._date_locale('2026-08-10T23:30:00.000Z'),
            datetime.date(2026, 8, 11),
        )

    def test_date_simple_acceptee(self):
        self.assertEqual(
            site_public._date_locale('2026-08-10'), datetime.date(2026, 8, 10)
        )

    def test_valeurs_vides_ou_illisibles(self):
        for valeur in (None, '', 'la semaine prochaine'):
            with self.subTest(valeur=valeur):
                self.assertIsNone(site_public._date_locale(valeur))


class SynchronisationTests(TestCase):
    def test_detection_des_deux_collections(self):
        resultats, api = synchroniser_avec(reponses())

        self.assertEqual(resultats['nouvelles'], 2)
        self.assertEqual(OffreDetectee.objects.count(), 2)
        self.assertIn('job-offers', api.urls[0])
        self.assertIn('tenders', api.urls[1])
        self.assertIn('status=published', api.urls[0])

    def test_champs_repris_correctement(self):
        synchroniser_avec(reponses())

        offre = OffreDetectee.objects.get(identifiant_externe=OFFRE_EMPLOI['id'])
        self.assertEqual(offre.source, OffreDetectee.Source.OFFRE_EMPLOI)
        self.assertEqual(offre.titre, 'Chef/fe Comptable, CTA-FSRDC')
        self.assertEqual(offre.date_publication, datetime.date(2026, 7, 27))
        self.assertEqual(offre.date_expiration, datetime.date(2026, 8, 10))
        self.assertEqual(offre.lieu, 'Kinshasa, République Démocratique du Congo')
        self.assertEqual(offre.etat, OffreDetectee.Etat.NOUVELLE)
        self.assertEqual(offre.type_dossier_suggere, Dossier.Type.OFFRE_EMPLOI)

    def test_le_type_depend_de_la_collection(self):
        synchroniser_avec(reponses())
        appel = OffreDetectee.objects.get(identifiant_externe=APPEL_OFFRES['id'])
        self.assertEqual(appel.type_dossier_suggere, Dossier.Type.APPEL_OFFRES)

    def test_seconde_synchronisation_ne_duplique_pas(self):
        synchroniser_avec(reponses())
        resultats, _ = synchroniser_avec(reponses())

        self.assertEqual(resultats['nouvelles'], 0)
        self.assertEqual(resultats['inchangees'], 2)
        self.assertEqual(OffreDetectee.objects.count(), 2)

    def test_offre_sans_identifiant_ignoree(self):
        """Sans identifiant stable, on créerait un doublon à chaque passage."""
        sans_id = dict(OFFRE_EMPLOI)
        del sans_id['id']
        resultats, _ = synchroniser_avec(reponses(emplois=[sans_id], appels=[]))

        self.assertEqual(resultats['ignorees'], 1)
        self.assertEqual(OffreDetectee.objects.count(), 0)

    def test_offre_sans_titre_ignoree(self):
        sans_titre = dict(OFFRE_EMPLOI, title_fr='', title_en='')
        resultats, _ = synchroniser_avec(reponses(emplois=[sans_titre], appels=[]))

        self.assertEqual(resultats['ignorees'], 1)
        self.assertEqual(OffreDetectee.objects.count(), 0)

    def test_repli_sur_l_anglais_si_le_francais_manque(self):
        sans_fr = dict(OFFRE_EMPLOI, title_fr='')
        synchroniser_avec(reponses(emplois=[sans_fr], appels=[]))
        self.assertEqual(OffreDetectee.objects.get().titre, 'Chief Accountant')

    def test_enveloppe_json_toleree(self):
        """L'API renvoie un tableau nu ; une enveloppe ne doit pas tout casser."""
        charges = [
            json.dumps({'data': [OFFRE_EMPLOI]}).encode(),
            json.dumps({'results': [APPEL_OFFRES]}).encode(),
        ]
        resultats, _ = synchroniser_avec(charges)
        self.assertEqual(resultats['nouvelles'], 2)

    def test_site_injoignable_leve_une_erreur_explicite(self):
        import urllib.error

        with mock.patch(
            'suivi.site_public.urllib.request.urlopen',
            side_effect=urllib.error.URLError('nom de domaine introuvable'),
        ):
            with self.assertRaises(site_public.SiteIndisponible) as contexte:
                site_public.synchroniser()
        self.assertIn('injoignable', str(contexte.exception))

    def test_reponse_non_json_levee_explicite(self):
        with self.assertRaises(site_public.SiteIndisponible):
            synchroniser_avec([b'<html>maintenance</html>', b'[]'])

    def test_rien_n_est_ecrit_si_le_site_repond_du_vide(self):
        resultats, _ = synchroniser_avec(reponses(emplois=[], appels=[]))
        self.assertEqual(resultats['nouvelles'], 0)
        self.assertEqual(OffreDetectee.objects.count(), 0)


class DivergenceTests(TestCase):
    """Une date limite modifiée après rattachement doit être signalée."""

    def setUp(self):
        self.projet = creer_projet('PAGDC')
        self.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        synchroniser_avec(reponses())
        self.offre = OffreDetectee.objects.get(identifiant_externe=OFFRE_EMPLOI['id'])

    def _rattacher(self):
        dossier = Dossier.objects.create(
            projet=self.projet, type=Dossier.Type.OFFRE_EMPLOI,
            intitule=self.offre.titre, reference='AO-1', auteur=self.admin,
        )
        self.offre.etat = OffreDetectee.Etat.RATTACHEE
        self.offre.dossier = dossier
        self.offre.save()
        return dossier

    def test_date_limite_modifiee_signalee(self):
        self._rattacher()
        modifiee = dict(OFFRE_EMPLOI, deadline='2026-08-20T14:00:00.000Z')

        resultats, _ = synchroniser_avec(reponses(emplois=[modifiee], appels=[]))

        self.assertEqual(resultats['divergences'], 1)
        self.offre.refresh_from_db()
        self.assertIn('10/08/2026', self.offre.divergence)
        self.assertIn('20/08/2026', self.offre.divergence)
        self.assertEqual(site_public.divergences_en_cours().count(), 1)

    def test_aucune_divergence_si_rien_ne_change(self):
        self._rattacher()
        resultats, _ = synchroniser_avec(reponses(emplois=[OFFRE_EMPLOI], appels=[]))

        self.assertEqual(resultats['divergences'], 0)
        self.offre.refresh_from_db()
        self.assertEqual(self.offre.divergence, '')

    def test_pas_de_divergence_sur_une_offre_non_rattachee(self):
        """Une offre en attente est simplement rafraîchie."""
        modifiee = dict(OFFRE_EMPLOI, deadline='2026-08-20T14:00:00.000Z')
        resultats, _ = synchroniser_avec(reponses(emplois=[modifiee], appels=[]))

        self.assertEqual(resultats['divergences'], 0)
        self.offre.refresh_from_db()
        self.assertEqual(self.offre.date_expiration, datetime.date(2026, 8, 20))


class CommandeTests(TestCase):
    def test_commande_nominale(self):
        sortie = io.StringIO()
        api = ApiSimulee(reponses())
        with mock.patch('suivi.site_public.urllib.request.urlopen', api):
            call_command('synchroniser_site', stdout=sortie)

        texte = sortie.getvalue()
        self.assertIn('Nouvelles offres détectées : 2', texte)
        self.assertIn('2 offre(s) en attente', texte)

    def test_echec_bruyant_par_defaut(self):
        import urllib.error

        with mock.patch(
            'suivi.site_public.urllib.request.urlopen',
            side_effect=urllib.error.URLError('coupure'),
        ):
            with self.assertRaises(CommandError):
                call_command('synchroniser_site', stdout=io.StringIO())

    def test_option_silencieuse_pour_la_tache_planifiee(self):
        """Une coupure réseau ne doit pas faire échouer la tâche cron."""
        import urllib.error

        sortie = io.StringIO()
        with mock.patch(
            'suivi.site_public.urllib.request.urlopen',
            side_effect=urllib.error.URLError('coupure'),
        ):
            call_command('synchroniser_site', silencieux_si_injoignable=True, stdout=sortie)
        self.assertIn('reportée', sortie.getvalue())


class VuesOffresDetecteesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.projet]
        )

    def setUp(self):
        synchroniser_avec(reponses())
        self.offre = OffreDetectee.objects.get(identifiant_externe=OFFRE_EMPLOI['id'])
        self.client.force_login(self.admin)

    def test_liste_des_offres_a_rattacher(self):
        reponse = self.client.get(reverse('suivi:offres_detectees'))
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'Chef/fe Comptable')

    def test_le_lecteur_n_y_a_pas_acces(self):
        self.client.force_login(self.lecteur)
        self.assertEqual(
            self.client.get(reverse('suivi:offres_detectees')).status_code, 403
        )

    def test_formulaire_de_rattachement_prerempli(self):
        reponse = self.client.get(reverse('suivi:rattacher_offre', args=[self.offre.pk]))
        self.assertEqual(reponse.status_code, 200)
        initial = reponse.context['formulaire'].initial
        self.assertEqual(initial['intitule'], 'Chef/fe Comptable, CTA-FSRDC')
        self.assertEqual(initial['date_expiration'], datetime.date(2026, 8, 10))
        self.assertEqual(initial['type'], Dossier.Type.OFFRE_EMPLOI)
        # Le projet et la référence n'existent pas côté site : rien à pré-remplir.
        self.assertNotIn('projet', initial)
        self.assertNotIn('reference', initial)

    def test_rattachement_cree_le_dossier_et_marque_l_offre(self):
        reponse = self.client.post(
            reverse('suivi:rattacher_offre', args=[self.offre.pk]),
            {
                'projet': self.projet.pk,
                'type': Dossier.Type.OFFRE_EMPLOI,
                'intitule': self.offre.titre,
                'reference': 'AMI/FSRDC/2026/030',
                'date_publication': '2026-07-27',
                'date_expiration': '2026-08-10',
            },
        )
        self.assertEqual(reponse.status_code, 302)

        dossier = Dossier.objects.get(reference='AMI/FSRDC/2026/030')
        self.assertEqual(dossier.auteur, self.admin)

        self.offre.refresh_from_db()
        self.assertEqual(self.offre.etat, OffreDetectee.Etat.RATTACHEE)
        self.assertEqual(self.offre.dossier, dossier)
        self.assertEqual(site_public.offres_a_rattacher().count(), 1)

    def test_rattachement_journalise_la_creation(self):
        self.client.post(
            reverse('suivi:rattacher_offre', args=[self.offre.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.OFFRE_EMPLOI,
             'intitule': self.offre.titre, 'reference': 'AMI/2026/031'},
        )
        dossier = Dossier.objects.get(reference='AMI/2026/031')
        self.assertEqual(dossier.evenements.count(), 1)

    def test_offre_deja_rattachee_introuvable(self):
        self.offre.etat = OffreDetectee.Etat.RATTACHEE
        self.offre.save()
        self.assertEqual(
            self.client.get(reverse('suivi:rattacher_offre', args=[self.offre.pk])).status_code,
            404,
        )

    def test_ignorer_une_offre(self):
        reponse = self.client.post(
            reverse('suivi:ignorer_offre', args=[self.offre.pk]), {'motif': 'Doublon'}
        )
        self.assertEqual(reponse.status_code, 302)

        self.offre.refresh_from_db()
        self.assertEqual(self.offre.etat, OffreDetectee.Etat.IGNOREE)
        self.assertEqual(self.offre.motif_ignoree, 'Doublon')
        self.assertEqual(site_public.offres_a_rattacher().count(), 1)

    def test_une_offre_ignoree_n_est_pas_redetectee(self):
        """La supprimer la ferait réapparaître au passage suivant."""
        self.client.post(reverse('suivi:ignorer_offre', args=[self.offre.pk]), {'motif': 'x'})
        synchroniser_avec(reponses())

        self.offre.refresh_from_db()
        self.assertEqual(self.offre.etat, OffreDetectee.Etat.IGNOREE)

    def test_le_lecteur_ne_peut_pas_ignorer(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.post(reverse('suivi:ignorer_offre', args=[self.offre.pk]))
        self.assertEqual(reponse.status_code, 403)
        self.offre.refresh_from_db()
        self.assertEqual(self.offre.etat, OffreDetectee.Etat.NOUVELLE)

    def test_pastille_de_navigation(self):
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertEqual(reponse.context['offres_a_rattacher'], 2)
        self.assertContains(reponse, 'pastille')

    def test_pas_de_pastille_pour_un_lecteur(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.get(reverse('suivi:tableau_de_bord'))
        self.assertNotIn('offres_a_rattacher', reponse.context)
