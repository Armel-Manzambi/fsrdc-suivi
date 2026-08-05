"""
Tests du calcul de statut — obligatoires au titre de §10.

Couvrent les treize statuts, **les bornes exactes** (veille, jour pile,
lendemain de chaque seuil), la priorité entre branches, le cycle de
resoumission après rejet, et la surcharge des délais par projet (§6).

`calculer_statut` étant une fonction pure, la majorité de ces tests n'a besoin
ni de base de données ni d'objets Django : des objets factices suffisent.
"""

import datetime
from types import SimpleNamespace

from django.test import TestCase, override_settings

from suivi.models import Dossier, Parametre, Projet
from suivi.statuts import (
    Delais,
    ResolveurDelais,
    Statut,
    calculer_statut,
    est_en_alerte,
)

AUJOURDHUI = datetime.date(2026, 6, 15)
DELAIS = Delais(
    avant_evaluation=3, relance_bailleur=14, preavis_expiration=3, correction_resoumission=7
)


def dossier(**kwargs):
    """Dossier factice : seuls les champs lus par calculer_statut sont requis."""
    champs = {'date_expiration': None, 'date_fin_evaluation': None}
    champs.update(kwargs)
    return SimpleNamespace(**champs)


def soumission(envoi, reaction=None, issue=None, numero=1):
    """Soumission factice, décalages exprimés en jours avant aujourd'hui."""
    return SimpleNamespace(
        numero=numero,
        date_envoi=AUJOURDHUI - jours(envoi),
        date_reaction=None if reaction is None else AUJOURDHUI - jours(reaction),
        issue=issue,
    )


def jours(n):
    return datetime.timedelta(days=n)


class BrancheReactionBailleurTests(TestCase):
    """Le bailleur a réagi : l'issue détermine la suite."""

    def test_issue_validee(self):
        s = soumission(envoi=20, reaction=5, issue=Dossier.Issue.VALIDE)
        self.assertEqual(calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.VALIDE)

    def test_issue_avec_observations(self):
        s = soumission(envoi=20, reaction=5, issue=Dossier.Issue.OBSERVATIONS)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.VALIDE_OBSERVATIONS
        )

    def test_reaction_sans_issue_demande_une_precision(self):
        """Cas absent de §5, présent dans l'outil réel : ne doit pas passer pour validé."""
        s = soumission(envoi=20, reaction=5, issue=None)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.ISSUE_A_PRECISER
        )

    def test_prime_sur_toutes_les_dates_du_dossier(self):
        d = dossier(date_expiration=AUJOURDHUI - jours(200), date_fin_evaluation=AUJOURDHUI - jours(150))
        s = soumission(envoi=100, reaction=1, issue=Dossier.Issue.VALIDE)
        self.assertEqual(calculer_statut(d, s, AUJOURDHUI, DELAIS), Statut.VALIDE)


class BrancheRejetEtResoumissionTests(TestCase):
    """
    Le rejet n'est pas terminal : le dossier est corrigé puis resoumis.
    Branche entièrement absente de la spécification écrite.
    """

    def test_rejet_recent_correction_en_cours(self):
        s = soumission(envoi=20, reaction=1, issue=Dossier.Issue.REJETE)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.REJETE_CORRECTION
        )

    def test_veille_du_seuil_reste_en_correction(self):
        s = soumission(envoi=20, reaction=6, issue=Dossier.Issue.REJETE)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.REJETE_CORRECTION
        )

    def test_jour_exact_du_seuil_declenche_l_alerte(self):
        """Borne : aujourd'hui - rejet == délai de correction (7 jours)."""
        s = soumission(envoi=20, reaction=7, issue=Dossier.Issue.REJETE)
        self.assertEqual(calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.A_RESOUMETTRE)

    def test_au_dela_du_seuil(self):
        s = soumission(envoi=40, reaction=30, issue=Dossier.Issue.REJETE)
        self.assertEqual(calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.A_RESOUMETTRE)

    def test_une_resoumission_repart_du_delai_de_relance(self):
        """Après resoumission, le décompte du délai bailleur repart de zéro."""
        s = soumission(envoi=2, numero=2)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.EN_ATTENTE_BAILLEUR
        )

    def test_une_resoumission_ancienne_redevient_relancable(self):
        s = soumission(envoi=20, numero=2)
        self.assertEqual(calculer_statut(dossier(), s, AUJOURDHUI, DELAIS), Statut.A_RELANCER)


class BrancheRelanceBailleurTests(TestCase):
    """Bornes exactes du délai de relance."""

    def test_veille_du_seuil_reste_en_attente(self):
        self.assertEqual(
            calculer_statut(dossier(), soumission(envoi=13), AUJOURDHUI, DELAIS),
            Statut.EN_ATTENTE_BAILLEUR,
        )

    def test_jour_exact_du_seuil_declenche_la_relance(self):
        self.assertEqual(
            calculer_statut(dossier(), soumission(envoi=14), AUJOURDHUI, DELAIS),
            Statut.A_RELANCER,
        )

    def test_envoi_le_jour_meme(self):
        self.assertEqual(
            calculer_statut(dossier(), soumission(envoi=0), AUJOURDHUI, DELAIS),
            Statut.EN_ATTENTE_BAILLEUR,
        )

    def test_prime_sur_la_fin_d_evaluation(self):
        d = dossier(date_expiration=AUJOURDHUI - jours(60), date_fin_evaluation=AUJOURDHUI - jours(40))
        self.assertEqual(
            calculer_statut(d, soumission(envoi=2), AUJOURDHUI, DELAIS),
            Statut.EN_ATTENTE_BAILLEUR,
        )


class BranchesSansSoumissionTests(TestCase):
    """Dossier jamais transmis au bailleur."""

    def test_evaluation_terminee(self):
        d = dossier(date_expiration=AUJOURDHUI - jours(30), date_fin_evaluation=AUJOURDHUI - jours(1))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.A_TRANSMETTRE)

    def test_sans_date_d_expiration(self):
        self.assertEqual(calculer_statut(dossier(), None, AUJOURDHUI, DELAIS), Statut.A_COMPLETER)

    def test_veille_du_seuil_d_evaluation(self):
        d = dossier(date_expiration=AUJOURDHUI - jours(2))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.EXPIRE_DELAI_EN_COURS)

    def test_jour_exact_du_seuil_d_evaluation(self):
        d = dossier(date_expiration=AUJOURDHUI - jours(3))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.A_EVALUER)

    def test_jour_exact_de_l_expiration_compte_comme_expire(self):
        """Cas limite tranché avec le Fonds : pas « expire bientôt » le jour J."""
        d = dossier(date_expiration=AUJOURDHUI)
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.EXPIRE_DELAI_EN_COURS)

    def test_veille_de_l_expiration(self):
        d = dossier(date_expiration=AUJOURDHUI + jours(1))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.EXPIRE_BIENTOT)

    def test_jour_exact_du_preavis(self):
        d = dossier(date_expiration=AUJOURDHUI + jours(3))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.EXPIRE_BIENTOT)

    def test_juste_avant_le_preavis(self):
        d = dossier(date_expiration=AUJOURDHUI + jours(4))
        self.assertEqual(calculer_statut(d, None, AUJOURDHUI, DELAIS), Statut.EN_COURS_PUBLICATION)


class CouvertureCompleteTests(TestCase):
    def test_les_treize_statuts_sont_atteignables(self):
        cas = {
            Statut.VALIDE: (dossier(), soumission(20, 5, Dossier.Issue.VALIDE)),
            Statut.VALIDE_OBSERVATIONS: (dossier(), soumission(20, 5, Dossier.Issue.OBSERVATIONS)),
            Statut.ISSUE_A_PRECISER: (dossier(), soumission(20, 5, None)),
            Statut.REJETE_CORRECTION: (dossier(), soumission(20, 1, Dossier.Issue.REJETE)),
            Statut.A_RESOUMETTRE: (dossier(), soumission(40, 20, Dossier.Issue.REJETE)),
            Statut.A_RELANCER: (dossier(), soumission(20)),
            Statut.EN_ATTENTE_BAILLEUR: (dossier(), soumission(1)),
            Statut.A_TRANSMETTRE: (dossier(date_fin_evaluation=AUJOURDHUI - jours(1)), None),
            Statut.A_COMPLETER: (dossier(), None),
            Statut.A_EVALUER: (dossier(date_expiration=AUJOURDHUI - jours(10)), None),
            Statut.EXPIRE_DELAI_EN_COURS: (dossier(date_expiration=AUJOURDHUI - jours(1)), None),
            Statut.EXPIRE_BIENTOT: (dossier(date_expiration=AUJOURDHUI + jours(2)), None),
            Statut.EN_COURS_PUBLICATION: (dossier(date_expiration=AUJOURDHUI + jours(60)), None),
        }
        for attendu, (d, s) in cas.items():
            with self.subTest(statut=attendu):
                self.assertEqual(calculer_statut(d, s, AUJOURDHUI, DELAIS), attendu)

    def test_trois_statuts_sont_en_alerte(self):
        """L'outil réel alerte aussi sur les dossiers à resoumettre, pas seulement §5."""
        for statut in (Statut.A_RELANCER, Statut.A_EVALUER, Statut.A_RESOUMETTRE):
            with self.subTest(statut=statut):
                self.assertTrue(est_en_alerte(statut))
        for statut in (
            Statut.VALIDE, Statut.VALIDE_OBSERVATIONS, Statut.ISSUE_A_PRECISER,
            Statut.REJETE_CORRECTION, Statut.EN_ATTENTE_BAILLEUR, Statut.A_TRANSMETTRE,
            Statut.A_COMPLETER, Statut.EXPIRE_DELAI_EN_COURS, Statut.EXPIRE_BIENTOT,
            Statut.EN_COURS_PUBLICATION,
        ):
            with self.subTest(statut=statut):
                self.assertFalse(est_en_alerte(statut))

    def test_type_de_date_invalide_refuse(self):
        with self.assertRaises(TypeError):
            calculer_statut(dossier(), None, '2026-06-15', DELAIS)


@override_settings(
    DELAI_AVANT_EVALUATION_DEFAUT=3,
    DELAI_RELANCE_BAILLEUR_DEFAUT=14,
    PREAVIS_EXPIRATION_DEFAUT=3,
    DELAI_CORRECTION_RESOUMISSION_DEFAUT=7,
)
class ResolutionDesDelaisTests(TestCase):
    """§6 — valeur du projet si définie, sinon globale, sinon configuration."""

    @classmethod
    def setUpTestData(cls):
        cls.pagdc = Projet.objects.create(code='PAGDC', libelle='PAGDC', bailleur='BAD')
        cls.padcv = Projet.objects.create(code='PADCV', libelle='PADCV', bailleur='BAD')

    def test_sans_parametre_les_valeurs_de_configuration_s_appliquent(self):
        delais = ResolveurDelais().pour_projet(self.pagdc.pk)
        self.assertEqual(delais.avant_evaluation, 3)
        self.assertEqual(delais.relance_bailleur, 14)
        self.assertEqual(delais.preavis_expiration, 3)
        self.assertEqual(delais.correction_resoumission, 7)

    def test_le_parametre_global_supplante_la_configuration(self):
        Parametre.objects.create(cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='30', projet=None)
        self.assertEqual(ResolveurDelais().pour_projet(self.pagdc.pk).relance_bailleur, 30)

    def test_le_parametre_projet_supplante_le_global(self):
        Parametre.objects.create(cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='30', projet=None)
        Parametre.objects.create(
            cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='21', projet=self.padcv
        )
        resolveur = ResolveurDelais()
        self.assertEqual(resolveur.pour_projet(self.padcv.pk).relance_bailleur, 21)
        self.assertEqual(resolveur.pour_projet(self.pagdc.pk).relance_bailleur, 30)

    def test_le_delai_de_correction_est_surchargeable_par_projet(self):
        Parametre.objects.create(
            cle=Parametre.Cle.DELAI_CORRECTION_RESOUMISSION, valeur='14', projet=self.padcv
        )
        resolveur = ResolveurDelais()
        self.assertEqual(resolveur.pour_projet(self.padcv.pk).correction_resoumission, 14)
        self.assertEqual(resolveur.pour_projet(self.pagdc.pk).correction_resoumission, 7)

    def test_valeur_non_numerique_ignoree_sans_planter(self):
        Parametre.objects.create(
            cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='quatorze', projet=self.padcv
        )
        self.assertEqual(ResolveurDelais().pour_projet(self.padcv.pk).relance_bailleur, 14)

    def test_effet_reel_sur_le_statut(self):
        Parametre.objects.create(
            cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, valeur='21', projet=self.padcv
        )
        resolveur = ResolveurDelais()
        s = soumission(envoi=15)
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, resolveur.pour_projet(self.pagdc.pk)),
            Statut.A_RELANCER,
        )
        self.assertEqual(
            calculer_statut(dossier(), s, AUJOURDHUI, resolveur.pour_projet(self.padcv.pk)),
            Statut.EN_ATTENTE_BAILLEUR,
        )

    def test_une_seule_requete_quel_que_soit_le_nombre_de_projets(self):
        """Garde-fou anti N+1 : la liste calcule le statut de nombreux dossiers."""
        with self.assertNumQueries(1):
            resolveur = ResolveurDelais()
        with self.assertNumQueries(0):
            for _ in range(50):
                resolveur.pour_projet(self.pagdc.pk)
                resolveur.pour_projet(self.padcv.pk)
