"""
Tests des vues de dossiers : portée, filtres, contrôles de saisie,
journal d'audit et verrouillage optimiste.
"""

import datetime

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from comptes.models import Utilisateur
from comptes.tests.factories import (
    creer_dossier,
    creer_projet,
    creer_soumission,
    creer_utilisateur,
)
from suivi.models import Dossier, EvenementDossier, Relance


def jours(n):
    return datetime.timedelta(days=n)


class PorteeVuesDossiersTests(TestCase):
    """Un dossier hors portée doit être introuvable, pas « interdit » (§3)."""

    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.chef_projet = creer_utilisateur(
            'projet@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.pagdc]
        )
        cls.dossier_pagdc = creer_dossier(cls.pagdc, cls.admin, 'AO-1')
        cls.dossier_axis = creer_dossier(cls.axis, cls.admin, 'AO-2')

    def test_liste_limitee_a_la_portee(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.get(reverse('suivi:liste_dossiers'))
        self.assertContains(reponse, 'AO-1')
        self.assertNotContains(reponse, 'AO-2')

    def test_fiche_hors_portee_introuvable(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.get(reverse('suivi:detail_dossier', args=[self.dossier_axis.pk]))
        self.assertEqual(reponse.status_code, 404)

    def test_modification_hors_portee_introuvable(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.get(reverse('suivi:modifier_dossier', args=[self.dossier_axis.pk]))
        self.assertEqual(reponse.status_code, 404)

    def test_modification_hors_portee_refusee_en_post(self):
        self.client.force_login(self.chef_projet)
        reponse = self.client.post(
            reverse('suivi:modifier_dossier', args=[self.dossier_axis.pk]),
            {'projet': self.axis.pk, 'type': Dossier.Type.AMI,
             'intitule': 'Détourné', 'reference': 'AO-2', 'version': 1},
        )
        self.assertEqual(reponse.status_code, 404)
        self.dossier_axis.refresh_from_db()
        self.assertNotEqual(self.dossier_axis.intitule, 'Détourné')

    def test_lecteur_ne_peut_pas_creer(self):
        self.client.force_login(self.lecteur)
        self.assertEqual(self.client.get(reverse('suivi:creer_dossier')).status_code, 403)

    def test_lecteur_ne_peut_pas_creer_en_post(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.post(
            reverse('suivi:creer_dossier'),
            {'projet': self.pagdc.pk, 'type': Dossier.Type.AMI,
             'intitule': 'Interdit', 'reference': 'AO-INTERDIT'},
        )
        self.assertEqual(reponse.status_code, 403)
        self.assertFalse(Dossier.objects.filter(reference='AO-INTERDIT').exists())

    def test_lecteur_ne_peut_pas_modifier(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.get(reverse('suivi:modifier_dossier', args=[self.dossier_pagdc.pk]))
        self.assertEqual(reponse.status_code, 403)

    def test_le_choix_de_projet_est_limite_a_la_portee(self):
        """Sinon un utilisateur pourrait créer un dossier dans un projet caché."""
        self.client.force_login(self.chef_projet)
        reponse = self.client.post(
            reverse('suivi:creer_dossier'),
            {'projet': self.axis.pk, 'type': Dossier.Type.AMI,
             'intitule': 'Détourné', 'reference': 'AO-X'},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(Dossier.objects.filter(reference='AO-X').exists())


class ControlesDeSaisieTests(TestCase):
    """§7.1 — les contrôles sont appliqués côté serveur."""

    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)

    def setUp(self):
        self.client.force_login(self.admin)
        self.aujourdhui = timezone.localdate()

    def _poster(self, **surcharges):
        donnees = {
            'projet': self.projet.pk,
            'type': Dossier.Type.APPEL_OFFRES,
            'intitule': 'Un appel d’offres',
            'reference': 'AO-100',
        }
        donnees.update(surcharges)
        return self.client.post(reverse('suivi:creer_dossier'), donnees)

    def test_creation_valide(self):
        reponse = self._poster(
            date_publication=(self.aujourdhui - jours(10)).isoformat(),
            date_expiration=(self.aujourdhui + jours(10)).isoformat(),
        )
        self.assertEqual(reponse.status_code, 302)
        self.assertTrue(Dossier.objects.filter(reference='AO-100').exists())

    def test_expiration_avant_publication_refusee(self):
        reponse = self._poster(
            date_publication=self.aujourdhui.isoformat(),
            date_expiration=(self.aujourdhui - jours(5)).isoformat(),
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'postérieure à la date de publication')
        self.assertFalse(Dossier.objects.filter(reference='AO-100').exists())

    def test_reference_dupliquee_dans_le_meme_projet_refusee(self):
        creer_dossier(self.projet, self.admin, 'AO-100')
        reponse = self._poster()
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'déjà utilisée')

    def test_meme_reference_autorisee_dans_un_autre_projet(self):
        autre = creer_projet('PADCV')
        creer_dossier(autre, self.admin, 'AO-100')
        self.assertEqual(self._poster().status_code, 302)

    def test_date_aberrante_refusee(self):
        reponse = self._poster(date_expiration='1998-05-04')
        self.assertEqual(reponse.status_code, 200)
        # Assertions sans apostrophe : Django les échappe en &#x27; dans le HTML.
        self.assertContains(reponse, 'Cette date semble erronée')

    def test_evaluation_avant_expiration_refusee(self):
        reponse = self._poster(
            date_expiration=self.aujourdhui.isoformat(),
            date_fin_evaluation=(self.aujourdhui - jours(5)).isoformat(),
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, 'ne peut pas se terminer avant')


class JournalAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_creation_journalisee(self):
        self.client.post(
            reverse('suivi:creer_dossier'),
            {'projet': self.projet.pk, 'type': Dossier.Type.AMI,
             'intitule': 'Nouveau', 'reference': 'AMI-1'},
        )
        dossier = Dossier.objects.get(reference='AMI-1')
        evenement = dossier.evenements.get()
        self.assertEqual(evenement.type_evenement, EvenementDossier.TypeEvenement.CREATION)
        self.assertEqual(evenement.utilisateur, self.admin)

    def test_modification_journalise_les_ecarts(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1', intitule='Ancien')
        self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Nouveau', 'reference': 'AO-1', 'version': dossier.version},
        )
        evenement = dossier.evenements.filter(
            type_evenement=EvenementDossier.TypeEvenement.MODIFICATION
        ).get()
        self.assertEqual(evenement.valeurs_avant['intitule'], 'Ancien')
        self.assertEqual(evenement.valeurs_apres['intitule'], 'Nouveau')
        self.assertNotIn('reference', evenement.valeurs_apres)

    def test_aucun_evenement_si_rien_ne_change(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1', intitule='Identique')
        self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Identique', 'reference': 'AO-1', 'version': dossier.version},
        )
        self.assertEqual(dossier.evenements.count(), 0)

    def test_transmission_qualifiee_comme_telle(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[dossier.pk]),
            {'date_envoi': timezone.localdate().isoformat()},
        )
        self.assertTrue(
            dossier.evenements.filter(
                type_evenement=EvenementDossier.TypeEvenement.TRANSMISSION
            ).exists()
        )

    def test_archivage_journalise_avec_motif(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        self.client.post(
            reverse('suivi:archiver_dossier', args=[dossier.pk]), {'motif': 'Marché attribué'}
        )
        dossier.refresh_from_db()
        self.assertTrue(dossier.est_archive)
        self.assertEqual(dossier.motif_archivage, 'Marché attribué')
        evenement = dossier.evenements.get(
            type_evenement=EvenementDossier.TypeEvenement.ARCHIVAGE
        )
        self.assertEqual(evenement.valeurs_apres['motif_archivage'], 'Marché attribué')

    def test_archivage_sans_motif_refuse(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        reponse = self.client.post(reverse('suivi:archiver_dossier', args=[dossier.pk]), {'motif': ''})
        self.assertEqual(reponse.status_code, 200)
        dossier.refresh_from_db()
        self.assertFalse(dossier.est_archive)

    def test_dossier_archive_non_modifiable(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1', est_archive=True)
        reponse = self.client.get(reverse('suivi:modifier_dossier', args=[dossier.pk]))
        self.assertEqual(reponse.status_code, 403)

    def test_relance_journalisee(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        self.client.post(
            reverse('suivi:ajouter_relance', args=[dossier.pk]),
            {'date': timezone.localdate().isoformat(), 'canal': Relance.Canal.EMAIL,
             'commentaire': 'Courriel de rappel'},
        )
        self.assertEqual(dossier.relances.count(), 1)
        self.assertTrue(
            dossier.evenements.filter(
                type_evenement=EvenementDossier.TypeEvenement.RELANCE
            ).exists()
        )

    def test_relance_future_refusee(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        reponse = self.client.post(
            reverse('suivi:ajouter_relance', args=[dossier.pk]),
            {'date': (timezone.localdate() + jours(5)).isoformat(), 'canal': Relance.Canal.EMAIL},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(dossier.relances.count(), 0)


class VerrouillageOptimisteTests(TestCase):
    """§7.2.2 — jamais d'écrasement silencieux."""

    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.collegue = creer_utilisateur('collegue@test.cd', Utilisateur.Role.COORDINATION)

    def test_la_version_est_incrementee_a_chaque_enregistrement(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1')
        self.assertEqual(dossier.version, 1)
        self.client.force_login(self.admin)
        self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Modifié', 'reference': 'AO-1', 'version': 1},
        )
        dossier.refresh_from_db()
        self.assertEqual(dossier.version, 2)

    def test_modification_concurrente_refusee_sans_ecraser(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1', intitule='Original')

        # Le collègue enregistre d'abord.
        self.client.force_login(self.collegue)
        self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Version du collègue', 'reference': 'AO-1', 'version': 1},
        )

        # Le second utilisateur avait ouvert le formulaire avant : version 1 périmée.
        self.client.force_login(self.admin)
        reponse = self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Ma version', 'reference': 'AO-1', 'version': 1},
            follow=True,
        )

        dossier.refresh_from_db()
        self.assertEqual(dossier.intitule, 'Version du collègue')
        self.assertContains(reponse, 'modifié par un autre utilisateur')

    def test_version_absente_ou_invalide_refusee(self):
        dossier = creer_dossier(self.projet, self.admin, 'AO-1', intitule='Original')
        self.client.force_login(self.admin)
        self.client.post(
            reverse('suivi:modifier_dossier', args=[dossier.pk]),
            {'projet': self.projet.pk, 'type': Dossier.Type.APPEL_OFFRES,
             'intitule': 'Sans version', 'reference': 'AO-1', 'version': 'n’importe quoi'},
            follow=True,
        )
        dossier.refresh_from_db()
        self.assertEqual(dossier.intitule, 'Original')


class FiltresListeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.padcv = creer_projet('PADCV')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc, cls.padcv]
        )
        aujourdhui = timezone.localdate()

        a_relancer = creer_dossier(cls.pagdc, cls.admin, 'AO-RELANCE',
                                   intitule='Construction école')
        creer_soumission(a_relancer, cls.admin, aujourdhui - jours(30))
        creer_dossier(cls.pagdc, cls.admin, 'AO-EVALUER',
                      intitule='Fourniture matériel',
                      date_expiration=aujourdhui - jours(30))
        creer_dossier(cls.padcv, cls.admin, 'EMPL-1',
                      type=Dossier.Type.OFFRE_EMPLOI,
                      intitule='Recrutement comptable',
                      date_expiration=aujourdhui + jours(60),
                      responsable=cls.referent)
        creer_dossier(cls.pagdc, cls.admin, 'AO-ARCHIVE',
                      intitule='Ancien marché', est_archive=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def _references(self, **parametres):
        reponse = self.client.get(reverse('suivi:liste_dossiers'), parametres)
        return {d.reference for d in reponse.context['page'].object_list}

    def test_sans_filtre_les_archives_sont_exclues(self):
        self.assertEqual(
            self._references(), {'AO-RELANCE', 'AO-EVALUER', 'EMPL-1'}
        )

    def test_inclusion_des_archives(self):
        self.assertIn('AO-ARCHIVE', self._references(archives='on'))

    def test_filtre_par_projet(self):
        self.assertEqual(self._references(projet=self.padcv.pk), {'EMPL-1'})

    def test_filtre_par_type(self):
        self.assertEqual(self._references(type=Dossier.Type.OFFRE_EMPLOI), {'EMPL-1'})

    def test_filtre_par_responsable(self):
        self.assertEqual(self._references(responsable=self.referent.pk), {'EMPL-1'})

    def test_recherche_plein_texte_sur_l_intitule(self):
        self.assertEqual(self._references(recherche='comptable'), {'EMPL-1'})

    def test_recherche_plein_texte_sur_la_reference(self):
        self.assertEqual(self._references(recherche='EVALUER'), {'AO-EVALUER'})

    def test_filtre_par_statut_calcule(self):
        """Le statut n'existe pas en base : ce filtre est le plus fragile."""
        self.assertEqual(self._references(statut='A_RELANCER'), {'AO-RELANCE'})
        self.assertEqual(self._references(statut='A_EVALUER'), {'AO-EVALUER'})

    def test_filtre_par_periode_d_expiration(self):
        aujourdhui = timezone.localdate()
        self.assertEqual(
            self._references(du=(aujourdhui + jours(1)).isoformat()), {'EMPL-1'}
        )

    def test_tri_invalide_ignore_sans_erreur(self):
        reponse = self.client.get(reverse('suivi:liste_dossiers'), {'tri': 'mot_de_passe'})
        self.assertEqual(reponse.status_code, 200)

    def test_requete_htmx_ne_renvoie_que_le_tableau(self):
        reponse = self.client.get(reverse('suivi:liste_dossiers'), HTTP_HX_REQUEST='true')
        self.assertEqual(reponse.status_code, 200)
        self.assertNotContains(reponse, '<body')
        self.assertContains(reponse, 'id="resultats"')


class TableauDeBordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pagdc = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.pagdc]
        )
        aujourdhui = timezone.localdate()
        a_relancer = creer_dossier(cls.pagdc, cls.admin, 'AO-1')
        creer_soumission(a_relancer, cls.admin, aujourdhui - jours(30))
        creer_dossier(cls.pagdc, cls.admin, 'AO-2', date_expiration=aujourdhui - jours(30))
        creer_dossier(cls.axis, cls.admin, 'AO-3', date_expiration=aujourdhui - jours(30))

    def test_compteurs_limites_a_la_portee(self):
        self.client.force_login(self.referent)
        indicateurs = self.client.get(reverse('suivi:tableau_de_bord')).context['indicateurs']
        self.assertEqual(indicateurs.total, 2)
        self.assertEqual(indicateurs.en_alerte, 2)

    def test_compteurs_complets_pour_l_admin(self):
        self.client.force_login(self.admin)
        indicateurs = self.client.get(reverse('suivi:tableau_de_bord')).context['indicateurs']
        self.assertEqual(indicateurs.total, 3)
        self.assertEqual(indicateurs.en_alerte, 3)


class CycleBailleurTests(TestCase):
    """
    Transmission, réaction, rejet et resoumission — le cycle repris de l'outil
    Excel en service, absent de la spécification écrite.
    """

    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.lecteur = creer_utilisateur(
            'lecteur@test.cd', Utilisateur.Role.LECTEUR, projets=[cls.projet]
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.aujourdhui = timezone.localdate()
        self.dossier = creer_dossier(
            self.projet, self.admin, 'AO-1',
            date_expiration=self.aujourdhui - jours(40),
            date_fin_evaluation=self.aujourdhui - jours(30),
        )

    def _transmettre(self, decalage=0):
        return self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': (self.aujourdhui - jours(decalage)).isoformat()},
        )

    def _reagir(self, issue, decalage=0, motif=''):
        return self.client.post(
            reverse('suivi:enregistrer_reaction', args=[self.dossier.pk]),
            {'date_reaction': (self.aujourdhui - jours(decalage)).isoformat(),
             'issue': issue, 'motif_rejet': motif},
        )

    def test_premiere_transmission_cree_la_soumission_numero_1(self):
        self._transmettre(decalage=2)
        soumission = self.dossier.soumissions.get()
        self.assertEqual(soumission.numero, 1)
        self.assertEqual(soumission.auteur, self.admin)

    def test_transmission_future_refusee(self):
        reponse = self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': (self.aujourdhui + jours(3)).isoformat()},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(self.dossier.soumissions.count(), 0)

    def test_transmission_avant_la_fin_d_evaluation_refusee(self):
        reponse = self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': (self.aujourdhui - jours(35)).isoformat()},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(self.dossier.soumissions.count(), 0)

    def test_pas_de_seconde_transmission_sans_rejet(self):
        self._transmettre(decalage=5)
        self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': self.aujourdhui.isoformat()},
        )
        self.assertEqual(self.dossier.soumissions.count(), 1)

    def test_rejet_sans_motif_refuse(self):
        self._transmettre(decalage=10)
        reponse = self._reagir(Dossier.Issue.REJETE, decalage=2, motif='')
        self.assertEqual(reponse.status_code, 200)
        self.dossier.soumissions.get().refresh_from_db()
        self.assertIsNone(self.dossier.soumissions.get().date_reaction)

    def test_reaction_anterieure_a_l_envoi_refusee(self):
        self._transmettre(decalage=5)
        reponse = self._reagir(Dossier.Issue.VALIDE, decalage=10)
        self.assertEqual(reponse.status_code, 200)
        self.assertIsNone(self.dossier.soumissions.get().date_reaction)

    def test_resoumission_apres_rejet(self):
        self._transmettre(decalage=20)
        self._reagir(Dossier.Issue.REJETE, decalage=10, motif='Critères à revoir.')
        self._transmettre(decalage=2)

        soumissions = list(self.dossier.soumissions.order_by('numero'))
        self.assertEqual([s.numero for s in soumissions], [1, 2])
        self.assertEqual(soumissions[0].issue, Dossier.Issue.REJETE)
        self.assertEqual(soumissions[0].motif_rejet, 'Critères à revoir.')
        self.assertIsNone(soumissions[1].date_reaction)
        self.assertTrue(
            self.dossier.evenements.filter(
                type_evenement=EvenementDossier.TypeEvenement.RESOUMISSION
            ).exists()
        )

    def test_resoumission_anterieure_au_rejet_refusee(self):
        """Contrôle repris de l'outil actuel."""
        self._transmettre(decalage=20)
        self._reagir(Dossier.Issue.REJETE, decalage=10, motif='Motif.')
        reponse = self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': (self.aujourdhui - jours(15)).isoformat()},
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(self.dossier.soumissions.count(), 1)

    def test_la_soumission_courante_est_la_derniere(self):
        self._transmettre(decalage=20)
        self._reagir(Dossier.Issue.REJETE, decalage=10, motif='Motif.')
        self._transmettre(decalage=2)
        self.assertEqual(self.dossier.soumission_courante.numero, 2)

    def test_le_delai_de_reaction_est_calcule_par_soumission(self):
        self._transmettre(decalage=20)
        self._reagir(Dossier.Issue.VALIDE, decalage=5)
        self.assertEqual(self.dossier.soumissions.get().delai_reaction, 15)

    def test_lecteur_ne_peut_pas_transmettre(self):
        self.client.force_login(self.lecteur)
        reponse = self.client.post(
            reverse('suivi:transmettre_au_bailleur', args=[self.dossier.pk]),
            {'date_envoi': self.aujourdhui.isoformat()},
        )
        self.assertEqual(reponse.status_code, 403)
        self.assertEqual(self.dossier.soumissions.count(), 0)

    def test_statut_apres_rejet_puis_delai_ecoule(self):
        from suivi.statuts import ResolveurDelais, Statut, calculer_statut

        self._transmettre(decalage=30)
        self._reagir(Dossier.Issue.REJETE, decalage=7, motif='Motif.')
        statut = calculer_statut(
            self.dossier, self.dossier.soumission_courante, self.aujourdhui,
            ResolveurDelais().pour_dossier(self.dossier),
        )
        self.assertEqual(statut, Statut.A_RESOUMETTRE)


class JournalAuditPagineTests(TestCase):
    """
    Le journal n'est jamais purgé : un dossier très actif en accumule des
    centaines. La fiche doit rester légère (§8).
    """

    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.axis = creer_projet('AXIS')
        cls.admin = creer_utilisateur('admin@test.cd', Utilisateur.Role.ADMIN)
        cls.referent = creer_utilisateur(
            'ref@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )
        cls.dossier = creer_dossier(cls.projet, cls.admin, 'AO-1')
        cls.dossier_axis = creer_dossier(cls.axis, cls.admin, 'AO-AXIS')

        for i in range(25):
            EvenementDossier.objects.create(
                dossier=cls.dossier,
                utilisateur=cls.admin,
                type_evenement=EvenementDossier.TypeEvenement.MODIFICATION,
                valeurs_avant={'intitule': f'Avant {i}'},
                valeurs_apres={'intitule': f'Après {i}'},
            )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_la_fiche_ne_charge_pas_tout_le_journal(self):
        reponse = self.client.get(reverse('suivi:detail_dossier', args=[self.dossier.pk]))
        self.assertEqual(len(reponse.context['evenements']), 10)
        self.assertEqual(reponse.context['nombre_evenements'], 25)
        self.assertTrue(reponse.context['journal_tronque'])

    def test_la_fiche_propose_le_journal_complet(self):
        reponse = self.client.get(reverse('suivi:detail_dossier', args=[self.dossier.pk]))
        self.assertContains(reponse, reverse('suivi:journal_dossier', args=[self.dossier.pk]))

    def test_pas_de_lien_si_le_journal_tient_sur_la_fiche(self):
        court = creer_dossier(self.projet, self.admin, 'AO-COURT')
        reponse = self.client.get(reverse('suivi:detail_dossier', args=[court.pk]))
        self.assertFalse(reponse.context['journal_tronque'])

    def test_le_journal_complet_est_pagine(self):
        reponse = self.client.get(reverse('suivi:journal_dossier', args=[self.dossier.pk]))
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.context['total'], 25)
        self.assertEqual(len(reponse.context['evenements']), 25)

    def test_le_journal_reste_soumis_a_la_portee(self):
        self.client.force_login(self.referent)
        reponse = self.client.get(reverse('suivi:journal_dossier', args=[self.dossier_axis.pk]))
        self.assertEqual(reponse.status_code, 404)

    def test_le_journal_exige_une_connexion(self):
        self.client.logout()
        reponse = self.client.get(reverse('suivi:journal_dossier', args=[self.dossier.pk]))
        self.assertEqual(reponse.status_code, 302)
        self.assertIn('connexion', reponse['Location'])
