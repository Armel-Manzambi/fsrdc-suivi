"""
Tests des notifications par e-mail (§7.2.1).

La **sélection des destinataires** est explicitement obligatoire au titre de
§10 : une erreur silencieuse à cet endroit ne préviendrait personne, c'est-à-dire
reproduirait exactement le défaut que l'application doit corriger.
"""

import datetime

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings

from comptes.models import Utilisateur
from comptes.tests.factories import (
    creer_dossier,
    creer_projet,
    creer_soumission,
    creer_utilisateur,
)
from suivi import notifications
from suivi.models import Dossier, Parametre
from suivi.statuts import Statut


def jours(n):
    return datetime.timedelta(days=n)


class BaseNotifications(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.aujourdhui = datetime.date(2026, 6, 15)
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')

        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.coordination = creer_utilisateur('coord@test.cd', Utilisateur.Role.COORDINATION)
        cls.referent = creer_utilisateur(
            'referent@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.autre_referent = creer_utilisateur(
            'autre@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.pagdc]
        )

    def _dossier_a_evaluer(self, projet, reference, responsable=None):
        return creer_dossier(
            projet, self.admin, reference,
            date_expiration=self.aujourdhui - jours(30),
            responsable=responsable,
        )

    def _dossier_a_relancer(self, projet, reference, responsable=None):
        dossier = creer_dossier(projet, self.admin, reference, responsable=responsable)
        creer_soumission(dossier, self.admin, self.aujourdhui - jours(40))
        return dossier


class DetectionDesAlertesTests(BaseNotifications):
    def test_seuls_les_statuts_d_alerte_sont_retenus(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-ALERTE')
        creer_dossier(self.pagdc, self.admin, 'AO-CALME',
                      date_expiration=self.aujourdhui + jours(60))

        alertes = notifications.dossiers_en_alerte(aujourdhui=self.aujourdhui)
        self.assertEqual({d.reference for d, _ in alertes}, {'AO-ALERTE'})

    def test_les_trois_types_d_alerte_sont_detectes(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-EVAL')
        self._dossier_a_relancer(self.pagdc, 'AO-RELANCE')
        rejete = creer_dossier(self.pagdc, self.admin, 'AO-RESOUMETTRE')
        creer_soumission(
            rejete, self.admin, self.aujourdhui - jours(40),
            date_reaction=self.aujourdhui - jours(20), issue=Dossier.Issue.REJETE,
            motif_rejet='À corriger.',
        )

        statuts = {s for _, s in notifications.dossiers_en_alerte(aujourdhui=self.aujourdhui)}
        self.assertEqual(
            statuts, {Statut.A_EVALUER, Statut.A_RELANCER, Statut.A_RESOUMETTRE}
        )

    def test_les_dossiers_archives_sont_exclus(self):
        creer_dossier(self.pagdc, self.admin, 'AO-ARCHIVE',
                      date_expiration=self.aujourdhui - jours(30), est_archive=True)
        self.assertEqual(notifications.dossiers_en_alerte(aujourdhui=self.aujourdhui), [])


class SelectionDesDestinatairesTests(BaseNotifications):
    """Exigence explicite de §10."""

    def test_le_responsable_assigne_est_le_destinataire(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        self.assertEqual(
            notifications.destinataires_pour_dossier(dossier), ['referent@test.cd']
        )

    def test_sans_responsable_on_retombe_sur_les_destinataires_par_defaut(self):
        Parametre.objects.create(
            cle=Parametre.Cle.DESTINATAIRES_DEFAUT, valeur='veille@test.cd, direction@test.cd'
        )
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-2')
        self.assertEqual(
            notifications.destinataires_pour_dossier(dossier),
            ['veille@test.cd', 'direction@test.cd'],
        )

    def test_responsable_desactive_bascule_sur_le_repli(self):
        """Sinon l'alerte partirait vers un compte qui ne consulte plus rien."""
        Parametre.objects.create(cle=Parametre.Cle.DESTINATAIRES_DEFAUT, valeur='veille@test.cd')
        self.referent.is_active = False
        self.referent.save()
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-3', responsable=self.referent)
        self.assertEqual(notifications.destinataires_pour_dossier(dossier), ['veille@test.cd'])

    def test_responsable_ayant_refuse_les_notifications_bascule_sur_le_repli(self):
        Parametre.objects.create(cle=Parametre.Cle.DESTINATAIRES_DEFAUT, valeur='veille@test.cd')
        self.referent.notifications_actives = False
        self.referent.save()
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-4', responsable=self.referent)
        self.assertEqual(notifications.destinataires_pour_dossier(dossier), ['veille@test.cd'])

    @override_settings(NOTIFICATIONS_ADMIN_EMAIL_DEFAUT='secours@test.cd')
    def test_sans_parametre_la_configuration_sert_de_repli(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-5')
        self.assertEqual(notifications.destinataires_pour_dossier(dossier), ['secours@test.cd'])

    @override_settings(NOTIFICATIONS_ADMIN_EMAIL_DEFAUT='')
    def test_aucun_repli_configure_ne_plante_pas(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-6')
        self.assertEqual(notifications.destinataires_pour_dossier(dossier), [])

    def test_les_comptes_ayant_refuse_les_notifications_sont_exclus(self):
        self.referent.notifications_actives = False
        self.referent.save()
        adresses = set(notifications.utilisateurs_notifiables().values_list('email', flat=True))
        self.assertNotIn('referent@test.cd', adresses)

    def test_les_comptes_desactives_sont_exclus(self):
        self.coordination.is_active = False
        self.coordination.save()
        adresses = set(notifications.utilisateurs_notifiables().values_list('email', flat=True))
        self.assertNotIn('coord@test.cd', adresses)


class ResumeQuotidienTests(BaseNotifications):
    def setUp(self):
        mail.outbox = []

    def _destinataires_envoyes(self):
        return {adresse for message in mail.outbox for adresse in message.to}

    def test_le_referent_ne_recoit_que_ses_dossiers(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-SIEN', responsable=self.referent)
        self._dossier_a_evaluer(self.pagdc, 'AO-COLLEGUE', responsable=self.autre_referent)

        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        message = next(m for m in mail.outbox if m.to == ['referent@test.cd'])
        self.assertIn('AO-SIEN', message.body)
        self.assertNotIn('AO-COLLEGUE', message.body)

    def test_un_referent_ne_recoit_rien_hors_de_sa_portee(self):
        self._dossier_a_evaluer(self.axis, 'AO-AXIS', responsable=self.admin)
        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)
        self.assertNotIn('referent@test.cd', self._destinataires_envoyes())

    def test_les_dossiers_non_assignes_vont_aux_referents_du_projet(self):
        """Sinon un dossier sans responsable n'atteindrait aucun agent du projet."""
        self._dossier_a_evaluer(self.pagdc, 'AO-ORPHELIN')
        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        message = next(m for m in mail.outbox if m.to == ['referent@test.cd'])
        self.assertIn('AO-ORPHELIN', message.body)

    def test_la_coordination_recoit_tout(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        self._dossier_a_evaluer(self.axis, 'AO-2', responsable=self.admin)

        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        message = next(m for m in mail.outbox if m.to == ['coord@test.cd'])
        self.assertIn('AO-1', message.body)
        self.assertIn('AO-2', message.body)

    def test_le_lecteur_recoit_aussi_le_resume(self):
        """La hiérarchie est en lecture seule, mais doit rester informée (§3)."""
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)
        self.assertIn('lecteur@test.cd', self._destinataires_envoyes())

    def test_vue_globale_a_l_administrateur(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        self._dossier_a_evaluer(self.axis, 'AO-2')

        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        globale = next(m for m in mail.outbox if 'Vue globale' in m.subject)
        self.assertEqual(globale.to, ['admin@test.cd'])
        self.assertIn('AO-1', globale.body)
        self.assertIn('AO-2', globale.body)

    def test_la_vue_globale_signale_les_dossiers_sans_responsable(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-ORPHELIN')
        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        globale = next(m for m in mail.outbox if 'Vue globale' in m.subject)
        self.assertIn('aucun responsable assigné', globale.body)
        self.assertIn('AO-ORPHELIN', globale.body)

    def test_aucun_message_sans_alerte(self):
        creer_dossier(self.pagdc, self.admin, 'AO-CALME',
                      date_expiration=self.aujourdhui + jours(90))
        self.assertEqual(notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui), 0)
        self.assertEqual(mail.outbox, [])

    def test_le_message_est_en_francais_et_lisible(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.envoyer_resume_quotidien(aujourdhui=self.aujourdhui)

        message = next(m for m in mail.outbox if m.to == ['referent@test.cd'])
        self.assertIn('Bonjour', message.body)
        self.assertIn('À évaluer', message.body)
        self.assertIn('15/06/2026', message.body)
        self.assertNotIn('{{', message.body)
        self.assertNotIn('{%', message.body)


class NotificationImmediateTests(BaseNotifications):
    def setUp(self):
        mail.outbox = []

    def test_notification_au_passage_en_alerte(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)

        envoyes = notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        self.assertEqual(envoyes, 1)
        self.assertEqual(mail.outbox[0].to, ['referent@test.cd'])
        self.assertIn('AO-1', mail.outbox[0].subject)
        dossier.refresh_from_db()
        self.assertEqual(dossier.alerte_notifiee, Statut.A_EVALUER)

    def test_pas_de_relance_quotidienne_pour_la_meme_alerte(self):
        """Renvoyer chaque jour la même alerte la ferait ignorer."""
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)

        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)
        mail.outbox = []
        envoyes = notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui + jours(1))

        self.assertEqual(envoyes, 0)
        self.assertEqual(mail.outbox, [])

    def test_un_changement_de_statut_d_alerte_redeclenche(self):
        dossier = self._dossier_a_relancer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)
        mail.outbox = []

        # Le bailleur rejette : le dossier passe d'« à relancer » à « à resoumettre ».
        soumission = dossier.soumission_courante
        soumission.date_reaction = self.aujourdhui - jours(20)
        soumission.issue = Dossier.Issue.REJETE
        soumission.motif_rejet = 'À corriger.'
        soumission.save()

        envoyes = notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)
        self.assertEqual(envoyes, 1)
        self.assertIn('resoumettre', mail.outbox[0].subject.lower())

    def test_sortie_d_alerte_puis_retour_redeclenche(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        # Le dossier est traité : l'évaluation est close, il sort d'alerte.
        dossier.date_fin_evaluation = self.aujourdhui
        dossier.save()
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)
        dossier.refresh_from_db()
        self.assertEqual(dossier.alerte_notifiee, '')

        # Il y retombe plus tard : une nouvelle notification doit partir.
        dossier.date_fin_evaluation = None
        dossier.save()
        mail.outbox = []
        self.assertEqual(
            notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui), 1
        )

    def test_alerte_sans_responsable_part_au_repli(self):
        Parametre.objects.create(cle=Parametre.Cle.DESTINATAIRES_DEFAUT, valeur='veille@test.cd')
        self._dossier_a_evaluer(self.pagdc, 'AO-ORPHELIN')

        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        self.assertEqual(mail.outbox[0].to, ['veille@test.cd'])
        self.assertIn('AUCUN', mail.outbox[0].body)


class CommandeNotificationsTests(BaseNotifications):
    def setUp(self):
        mail.outbox = []

    def test_la_commande_envoie_alertes_et_resume(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        call_command('envoyer_notifications', verbosity=0)

        sujets = [message.subject for message in mail.outbox]
        self.assertTrue(any('AO-1' in sujet for sujet in sujets))
        self.assertTrue(any('demande une action' in sujet for sujet in sujets))

    def test_option_resume_seulement(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        call_command('envoyer_notifications', resume_seulement=True, verbosity=0)

        dossier.refresh_from_db()
        self.assertEqual(dossier.alerte_notifiee, '')
        self.assertTrue(all('demande' in m.subject or 'Vue globale' in m.subject
                            for m in mail.outbox))

    def test_option_alertes_seulement(self):
        self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        call_command('envoyer_notifications', alertes_seulement=True, verbosity=0)

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('AO-1', mail.outbox[0].subject)


class AlerteEtArchivageTests(BaseNotifications):
    """
    Un dossier archivé alors qu'il était en alerte ne doit pas garder sa mémoire
    d'alerte : son désarchivage ultérieur ne préviendrait plus personne.
    """

    def setUp(self):
        mail.outbox = []

    def test_l_archivage_efface_la_memoire_d_alerte(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)
        dossier.refresh_from_db()
        self.assertEqual(dossier.alerte_notifiee, Statut.A_EVALUER)

        dossier.est_archive = True
        dossier.save()
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        dossier.refresh_from_db()
        self.assertEqual(dossier.alerte_notifiee, '')

    def test_le_desarchivage_redeclenche_une_alerte(self):
        dossier = self._dossier_a_evaluer(self.pagdc, 'AO-1', responsable=self.referent)
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        dossier.est_archive = True
        dossier.save()
        notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        dossier.est_archive = False
        dossier.save()
        mail.outbox = []
        envoyes = notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui)

        self.assertEqual(envoyes, 1)
        self.assertEqual(mail.outbox[0].to, ['referent@test.cd'])

    def test_un_dossier_archive_ne_recoit_aucune_alerte(self):
        creer_dossier(
            self.pagdc, self.admin, 'AO-ARCHIVE',
            date_expiration=self.aujourdhui - jours(30),
            responsable=self.referent, est_archive=True,
        )
        self.assertEqual(
            notifications.notifier_nouvelles_alertes(aujourdhui=self.aujourdhui), 0
        )
        self.assertEqual(mail.outbox, [])
