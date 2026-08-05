"""
Test de la limitation des tentatives de connexion (§8).

Le verrouillage porte sur la combinaison (adresse IP, identifiant) : un tiers
ne doit pas pouvoir bloquer le compte d'un collègue en saisissant volontairement
de mauvais mots de passe depuis un autre poste.
"""

from django.test import TestCase, override_settings
from django.urls import reverse

from axes.helpers import get_client_str  # noqa: F401  (import validé au chargement)
from axes.models import AccessAttempt

from comptes.models import Utilisateur
from comptes.tests.factories import MOT_DE_PASSE, creer_projet, creer_utilisateur


@override_settings(AXES_FAILURE_LIMIT=3)
class VerrouillageConnexionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.projet = creer_projet('PAGDC')
        cls.utilisateur = creer_utilisateur(
            'cible@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )
        cls.autre = creer_utilisateur(
            'autre@test.cd', Utilisateur.Role.PROJET, projets=[cls.projet]
        )

    def setUp(self):
        AccessAttempt.objects.all().delete()

    def _tenter(self, email, mot_de_passe, ip='10.0.0.1'):
        return self.client.post(
            reverse('comptes:connexion'),
            {'username': email, 'password': mot_de_passe},
            REMOTE_ADDR=ip,
        )

    def test_verrouillage_apres_le_nombre_maximal_de_tentatives(self):
        for _ in range(3):
            self._tenter('cible@test.cd', 'mauvais')

        # Le bon mot de passe ne doit plus suffire une fois le seuil atteint.
        # axes répond 429 « Trop de requêtes » une fois le seuil atteint.
        reponse = self._tenter('cible@test.cd', MOT_DE_PASSE)
        self.assertEqual(reponse.status_code, 429)
        self.assertFalse(reponse.wsgi_request.user.is_authenticated)

    def test_les_tentatives_en_deca_du_seuil_ne_verrouillent_pas(self):
        for _ in range(2):
            self._tenter('cible@test.cd', 'mauvais')

        reponse = self._tenter('cible@test.cd', MOT_DE_PASSE)
        self.assertRedirects(reponse, reverse('suivi:tableau_de_bord'))

    def test_un_compte_tiers_n_est_pas_bloque_par_les_echecs_d_un_autre(self):
        """
        Cas typique du Fonds : plusieurs postes derrière une même adresse IP
        publique. Les échecs d'un agent ne doivent pas verrouiller ses collègues.
        """
        for _ in range(3):
            self._tenter('cible@test.cd', 'mauvais')

        reponse = self._tenter('autre@test.cd', MOT_DE_PASSE, ip='10.0.0.1')
        self.assertRedirects(reponse, reverse('suivi:tableau_de_bord'))

    def test_le_verrouillage_ne_suit_pas_l_utilisateur_sur_une_autre_ip(self):
        """
        Contrepartie assumée du verrouillage par combinaison : le blocage est
        lié au poste. Documenté dans DECISIONS.md.
        """
        for _ in range(3):
            self._tenter('cible@test.cd', 'mauvais', ip='10.0.0.1')

        reponse = self._tenter('cible@test.cd', MOT_DE_PASSE, ip='10.0.0.2')
        self.assertRedirects(reponse, reverse('suivi:tableau_de_bord'))

    def test_une_connexion_reussie_remet_le_compteur_a_zero(self):
        self._tenter('cible@test.cd', 'mauvais')
        self._tenter('cible@test.cd', 'mauvais')
        self._tenter('cible@test.cd', MOT_DE_PASSE)
        self.client.logout()

        # Après réinitialisation, deux nouveaux échecs ne doivent pas verrouiller.
        self._tenter('cible@test.cd', 'mauvais')
        self._tenter('cible@test.cd', 'mauvais')
        reponse = self._tenter('cible@test.cd', MOT_DE_PASSE)
        self.assertRedirects(reponse, reverse('suivi:tableau_de_bord'))
