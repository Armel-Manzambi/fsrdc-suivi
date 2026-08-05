"""
Calcul du statut d'un dossier et résolution des paramètres de délai.

Cette implémentation suit le cycle **réellement en service** dans le classeur
Excel du Fonds, plus large que celui décrit en §5 de la spécification : un
dossier rejeté par le bailleur est corrigé puis resoumis, et cette branche
produit trois statuts et une alerte que la spec ne mentionne pas.
Justification détaillée dans DECISIONS.md.

`calculer_statut()` est une **fonction pure** : elle ne lit ni la base ni
l'horloge. La date du jour, les délais et la soumission courante lui sont
fournis. C'est ce qui la rend testable sur les bornes exactes et réutilisable
à l'identique par la liste, le tableau de bord, les notifications et les exports.
"""

import datetime
from dataclasses import dataclass

from django.conf import settings


class Statut:
    """Statuts possibles, dans l'ordre de priorité d'évaluation."""

    VALIDE = 'VALIDE'
    VALIDE_OBSERVATIONS = 'VALIDE_OBSERVATIONS'
    ISSUE_A_PRECISER = 'ISSUE_A_PRECISER'
    A_RESOUMETTRE = 'A_RESOUMETTRE'
    REJETE_CORRECTION = 'REJETE_CORRECTION'
    A_RELANCER = 'A_RELANCER'
    EN_ATTENTE_BAILLEUR = 'EN_ATTENTE_BAILLEUR'
    A_TRANSMETTRE = 'A_TRANSMETTRE'
    A_COMPLETER = 'A_COMPLETER'
    A_EVALUER = 'A_EVALUER'
    EXPIRE_DELAI_EN_COURS = 'EXPIRE_DELAI_EN_COURS'
    EXPIRE_BIENTOT = 'EXPIRE_BIENTOT'
    EN_COURS_PUBLICATION = 'EN_COURS_PUBLICATION'


LIBELLES = {
    Statut.VALIDE: 'Validé par le bailleur',
    Statut.VALIDE_OBSERVATIONS: 'Validé avec observations',
    Statut.ISSUE_A_PRECISER: 'Issue à préciser',
    Statut.A_RESOUMETTRE: 'À corriger et resoumettre',
    Statut.REJETE_CORRECTION: 'Rejeté, correction en cours',
    Statut.A_RELANCER: 'À relancer',
    Statut.EN_ATTENTE_BAILLEUR: 'En attente bailleur',
    Statut.A_TRANSMETTRE: 'À transmettre au bailleur',
    Statut.A_COMPLETER: 'À compléter',
    Statut.A_EVALUER: 'À évaluer',
    Statut.EXPIRE_DELAI_EN_COURS: 'Expiré, délai en cours',
    Statut.EXPIRE_BIENTOT: 'Expire bientôt',
    Statut.EN_COURS_PUBLICATION: 'En cours de publication',
}

# Classes CSS reprenant les codes couleur de l'outil actuel : jaune = expire
# bientôt, orange = à évaluer, rouge = relancer, saumon = rejeté (correction en
# cours), violet = à corriger et resoumettre, vert = validé, gris = neutre.
CLASSES_CSS = {
    Statut.VALIDE: 'statut--valide',
    Statut.VALIDE_OBSERVATIONS: 'statut--observations',
    Statut.ISSUE_A_PRECISER: 'statut--a-preciser',
    Statut.A_RESOUMETTRE: 'statut--a-resoumettre',
    Statut.REJETE_CORRECTION: 'statut--rejete',
    Statut.A_RELANCER: 'statut--a-relancer',
    Statut.EN_ATTENTE_BAILLEUR: 'statut--attente-bailleur',
    Statut.A_TRANSMETTRE: 'statut--a-transmettre',
    Statut.A_COMPLETER: 'statut--a-completer',
    Statut.A_EVALUER: 'statut--a-evaluer',
    Statut.EXPIRE_DELAI_EN_COURS: 'statut--neutre',
    Statut.EXPIRE_BIENTOT: 'statut--expire-bientot',
    Statut.EN_COURS_PUBLICATION: 'statut--neutre',
}

# Les trois statuts qui déclenchent une notification. Source unique utilisée par
# la tâche planifiée — ne pas dupliquer cette liste ailleurs.
STATUTS_ALERTE = frozenset({Statut.A_RELANCER, Statut.A_EVALUER, Statut.A_RESOUMETTRE})

# Statuts terminaux : le dossier ne demande plus rien.
STATUTS_CLOS = frozenset({Statut.VALIDE, Statut.VALIDE_OBSERVATIONS})

# Ordre d'affichage : le plus urgent d'abord.
ORDRE_AFFICHAGE = [
    Statut.A_RELANCER,
    Statut.A_RESOUMETTRE,
    Statut.A_EVALUER,
    Statut.ISSUE_A_PRECISER,
    Statut.A_TRANSMETTRE,
    Statut.EXPIRE_BIENTOT,
    Statut.EXPIRE_DELAI_EN_COURS,
    Statut.A_COMPLETER,
    Statut.REJETE_CORRECTION,
    Statut.EN_ATTENTE_BAILLEUR,
    Statut.EN_COURS_PUBLICATION,
    Statut.VALIDE,
    Statut.VALIDE_OBSERVATIONS,
]


@dataclass(frozen=True)
class Delais:
    """Délais applicables à un dossier, déjà résolus (projet sinon global)."""

    avant_evaluation: int
    relance_bailleur: int
    preavis_expiration: int
    correction_resoumission: int


def delais_par_defaut():
    """Valeurs de repli issues de la configuration, si aucun Parametre n'existe."""
    return Delais(
        avant_evaluation=settings.DELAI_AVANT_EVALUATION_DEFAUT,
        relance_bailleur=settings.DELAI_RELANCE_BAILLEUR_DEFAUT,
        preavis_expiration=settings.PREAVIS_EXPIRATION_DEFAUT,
        correction_resoumission=settings.DELAI_CORRECTION_RESOUMISSION_DEFAUT,
    )


class ResolveurDelais:
    """
    Résout les délais applicables par projet : valeur du projet si définie,
    sinon valeur globale, sinon valeur de configuration.

    Charge tous les paramètres en une seule requête. Indispensable pour la liste
    et le tableau de bord, qui calculent le statut de nombreux dossiers : une
    résolution naïve produirait une requête par dossier.
    """

    _CLES = {
        'avant_evaluation': 'DELAI_AVANT_EVALUATION',
        'relance_bailleur': 'DELAI_RELANCE_BAILLEUR',
        'preavis_expiration': 'PREAVIS_EXPIRATION',
        'correction_resoumission': 'DELAI_CORRECTION_RESOUMISSION',
    }

    def __init__(self):
        from suivi.models import Parametre

        self._globaux = {}
        self._par_projet = {}

        for parametre in Parametre.objects.filter(cle__in=self._CLES.values()):
            try:
                valeur = int(parametre.valeur)
            except (TypeError, ValueError):
                # Une valeur non numérique saisie en base ne doit pas faire
                # échouer tout l'écran : on ignore et on retombe sur le défaut.
                continue
            if parametre.projet_id is None:
                self._globaux[parametre.cle] = valeur
            else:
                self._par_projet.setdefault(parametre.projet_id, {})[parametre.cle] = valeur

        self._defauts = delais_par_defaut()

    def pour_projet(self, projet_id):
        surcharges = self._par_projet.get(projet_id, {})

        def resoudre(attribut):
            cle = self._CLES[attribut]
            if cle in surcharges:
                return surcharges[cle]
            if cle in self._globaux:
                return self._globaux[cle]
            return getattr(self._defauts, attribut)

        return Delais(**{attribut: resoudre(attribut) for attribut in self._CLES})

    def pour_dossier(self, dossier):
        return self.pour_projet(dossier.projet_id)


def calculer_statut(dossier, soumission, aujourdhui, delais):
    """
    Statut d'un dossier à une date donnée.

    Fonction pure : aucun accès base ni horloge. `soumission` est la soumission
    courante (la dernière au bailleur) ou None si le dossier n'a jamais été
    transmis ; l'appelant est responsable de l'avoir chargée.
    """
    if not isinstance(aujourdhui, datetime.date):
        raise TypeError("« aujourdhui » doit être une date.")

    from suivi.models import Dossier

    if soumission is not None:
        # 1. Le bailleur a réagi : l'issue détermine la suite.
        if soumission.date_reaction is not None:
            if soumission.issue == Dossier.Issue.VALIDE:
                return Statut.VALIDE
            if soumission.issue == Dossier.Issue.OBSERVATIONS:
                return Statut.VALIDE_OBSERVATIONS

            if soumission.issue == Dossier.Issue.REJETE:
                # Le rejet n'est pas terminal : le dossier doit être corrigé
                # puis resoumis. Passé le délai de correction, c'est une alerte.
                jours = (aujourdhui - soumission.date_reaction).days
                if jours >= delais.correction_resoumission:
                    return Statut.A_RESOUMETTRE
                return Statut.REJETE_CORRECTION

            # Date de réaction saisie sans issue : l'agent doit compléter.
            return Statut.ISSUE_A_PRECISER

        # 2. Transmis, sans réaction : relance selon le délai du projet.
        if (aujourdhui - soumission.date_envoi).days >= delais.relance_bailleur:
            return Statut.A_RELANCER
        return Statut.EN_ATTENTE_BAILLEUR

    # 3. Évaluation terminée : il reste à transmettre au bailleur.
    if dossier.date_fin_evaluation is not None:
        return Statut.A_TRANSMETTRE

    # 4. Sans date d'expiration, le dossier est incomplet.
    if dossier.date_expiration is None:
        return Statut.A_COMPLETER

    # 5. Délai après expiration écoulé : l'évaluation doit être lancée.
    if aujourdhui >= dossier.date_expiration + datetime.timedelta(days=delais.avant_evaluation):
        return Statut.A_EVALUER

    # 6. Expiré, mais le délai avant évaluation court encore.
    #    Comparaison « >= » et non « > » : le jour même de l'expiration compte
    #    comme expiré (décision prise avec le Fonds, voir DECISIONS.md).
    if aujourdhui >= dossier.date_expiration:
        return Statut.EXPIRE_DELAI_EN_COURS

    # 7. Expiration proche.
    if (dossier.date_expiration - aujourdhui).days <= delais.preavis_expiration:
        return Statut.EXPIRE_BIENTOT

    # 8. Rien à signaler.
    return Statut.EN_COURS_PUBLICATION


def libelle(statut):
    return LIBELLES[statut]


def classe_css(statut):
    return CLASSES_CSS[statut]


def est_en_alerte(statut):
    return statut in STATUTS_ALERTE
