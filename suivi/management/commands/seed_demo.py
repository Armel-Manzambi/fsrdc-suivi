"""
Jeu de données de démonstration reproductible (§10), couvrant chaque branche du
calcul de statut — y compris le cycle de resoumission repris de l'outil Excel
en service, et les cas limites exacts.

Idempotent : peut être relancé sans dupliquer les données (get_or_create).
Ne jamais exécuter en production : mot de passe unique et connu pour tous les
comptes de démonstration.
"""

import datetime

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from suivi.models import Dossier, Parametre, Projet, Soumission, UtilisateurProjet

MOT_DE_PASSE_DEMO = 'DemoFSRDC2026!'

# Valeurs par défaut utilisées pour construire les dates de démonstration —
# doivent rester cohérentes avec Parametre / settings (§6).
DELAI_AVANT_EVALUATION = 3
DELAI_RELANCE_BAILLEUR = 14
PREAVIS_EXPIRATION = 3
DELAI_CORRECTION = 7


class Command(BaseCommand):
    help = 'Crée un jeu de données de démonstration couvrant tous les statuts.'

    @transaction.atomic
    def handle(self, *args, **options):
        aujourdhui = datetime.date.today()
        jours = datetime.timedelta
        Utilisateur = get_user_model()

        # --- Projets (libellés repris de la feuille « Listes » du classeur) ---
        projets = {}
        for code, libelle in [
            ('PAGDC', 'Projet d’Appui à la Gouvernance et au Développement des Compétences'),
            ('PADCV', 'Projet d’Appui au Développement des Chaînes de Valeur'),
            ('PRECAPE', 'Projet de réponse à la crise en appui aux populations affectées dans l’Est'),
            ('AXIS', 'AXIS'),
        ]:
            projet, _ = Projet.objects.get_or_create(
                code=code,
                defaults={'libelle': libelle, 'bailleur': 'Banque Africaine de Développement'},
            )
            projets[code] = projet

        # PADCV a un délai de relance bailleur plus long que la valeur globale (§6).
        Parametre.objects.get_or_create(
            cle=Parametre.Cle.DELAI_RELANCE_BAILLEUR, projet=projets['PADCV'],
            defaults={'valeur': '21'},
        )

        # --- Utilisateurs (profils repris de la feuille « Utilisateurs ») ---
        def creer(email, nom, role, codes_projets=()):
            utilisateur, _ = Utilisateur.objects.get_or_create(
                email=email,
                defaults={
                    'nom_complet': nom,
                    'role': role,
                    'is_staff': role == Utilisateur.Role.ADMIN,
                    'is_superuser': role == Utilisateur.Role.ADMIN,
                },
            )
            utilisateur.set_password(MOT_DE_PASSE_DEMO)
            utilisateur.save()
            for code in codes_projets:
                UtilisateurProjet.objects.get_or_create(
                    utilisateur=utilisateur, projet=projets[code]
                )
            return utilisateur

        admin = creer('admin@fondsocial.cd', 'Chargé du Numérique', Utilisateur.Role.ADMIN)
        coordination = creer(
            'coordination@fondsocial.cd', 'Assistant passation des marchés',
            Utilisateur.Role.COORDINATION,
        )
        resp_pagdc = creer(
            'referent.pagdc@fondsocial.cd', 'Chargé de projet PAGDC',
            Utilisateur.Role.PROJET, ['PAGDC'],
        )
        resp_multi = creer(
            'referent.padcv-precape@fondsocial.cd', 'Chargé de projet PADCV/PRECAPE',
            Utilisateur.Role.PROJET, ['PADCV', 'PRECAPE'],
        )
        creer('hierarchie@fondsocial.cd', 'Direction', Utilisateur.Role.LECTEUR,
              list(projets))

        responsables = [resp_pagdc, resp_multi, coordination]

        # --- Dossiers : un par branche de calcul, bornes exactes comprises ---
        # `soumissions` = liste de (jours_depuis_envoi, jours_depuis_reaction, issue, motif).
        # `None` en 2e position signifie « pas encore de réaction ».
        cas = [
            dict(
                reference='AO-2026-001', intitule='Validé sans réserve',
                publication=-60, expiration=-45, fin_evaluation=-30,
                soumissions=[(25, 10, Dossier.Issue.VALIDE, '')],
                note='Statut attendu : VALIDÉ',
            ),
            dict(
                reference='AO-2026-002', intitule='Validé avec observations',
                publication=-60, expiration=-45, fin_evaluation=-30,
                soumissions=[(25, 10, Dossier.Issue.OBSERVATIONS, 'Préciser le calendrier d’exécution.')],
                note='Statut attendu : VALIDÉ AVEC OBSERVATIONS',
            ),
            dict(
                reference='AO-2026-003', intitule='À relancer, borne exacte du délai',
                publication=-60, expiration=-45, fin_evaluation=-30,
                soumissions=[(DELAI_RELANCE_BAILLEUR, None, None, '')],
                note='Statut attendu : À RELANCER (aujourd’hui - envoi == délai)',
            ),
            dict(
                reference='EMPL-2026-004', intitule='En attente du bailleur',
                publication=-30, expiration=-20, fin_evaluation=-10,
                soumissions=[(5, None, None, '')],
                note='Statut attendu : EN ATTENTE BAILLEUR',
            ),
            dict(
                reference='AMI-2026-005', intitule='À transmettre au bailleur',
                publication=-30, expiration=-15, fin_evaluation=-2,
                soumissions=[],
                note='Statut attendu : À TRANSMETTRE AU BAILLEUR',
            ),
            dict(
                reference='AO-2026-006', intitule='Fiche incomplète, sans date d’expiration',
                publication=-5, expiration=None, fin_evaluation=None,
                soumissions=[],
                note='Statut attendu : À COMPLÉTER',
            ),
            dict(
                reference='AO-2026-007', intitule='À évaluer, borne exacte',
                publication=-30, expiration=-DELAI_AVANT_EVALUATION, fin_evaluation=None,
                soumissions=[],
                note='Statut attendu : À ÉVALUER (aujourd’hui == expiration + délai)',
            ),
            dict(
                reference='AO-2026-008', intitule='Expiré, délai en cours',
                publication=-20, expiration=-1, fin_evaluation=None,
                soumissions=[],
                note='Statut attendu : EXPIRÉ, DÉLAI EN COURS',
            ),
            dict(
                reference='AO-2026-009', intitule='Expire aujourd’hui même',
                publication=-20, expiration=0, fin_evaluation=None,
                soumissions=[],
                note='Cas limite tranché avec le Fonds : EXPIRÉ dès le jour J',
            ),
            dict(
                reference='AO-2026-010', intitule='Expire bientôt, borne exacte',
                publication=-10, expiration=PREAVIS_EXPIRATION, fin_evaluation=None,
                soumissions=[],
                note='Statut attendu : EXPIRE BIENTÔT (expiration - aujourd’hui == préavis)',
            ),
            dict(
                reference='EMPL-2026-011', intitule='En cours de publication',
                publication=-2, expiration=20, fin_evaluation=None,
                soumissions=[],
                note='Statut attendu : EN COURS DE PUBLICATION',
            ),
            dict(
                reference='AO-2026-012', intitule='Rejeté, correction en cours',
                publication=-60, expiration=-45, fin_evaluation=-35,
                soumissions=[(20, 1, Dossier.Issue.REJETE,
                              'Critères de qualification insuffisamment détaillés ; '
                              'revoir la section III du DAO.')],
                note='Statut attendu : REJETÉ, CORRECTION EN COURS',
            ),
            dict(
                reference='AO-2026-013', intitule='À corriger et resoumettre, borne exacte',
                publication=-70, expiration=-55, fin_evaluation=-45,
                soumissions=[(30, DELAI_CORRECTION, Dossier.Issue.REJETE,
                              'Estimation budgétaire non justifiée.')],
                note='Statut attendu : À CORRIGER ET RESOUMETTRE (alerte, borne exacte)',
            ),
            dict(
                reference='AO-2026-014', intitule='Resoumis après un premier rejet',
                publication=-90, expiration=-75, fin_evaluation=-65,
                soumissions=[
                    (55, 40, Dossier.Issue.REJETE, 'Spécifications techniques incomplètes.'),
                    (5, None, None, ''),
                ],
                note='Deux soumissions : la n°2 est en attente. Statut : EN ATTENTE BAILLEUR',
            ),
            dict(
                reference='AO-2026-015', intitule='Réaction reçue, issue non saisie',
                publication=-50, expiration=-40, fin_evaluation=-30,
                soumissions=[(20, 3, None, '')],
                note='Statut attendu : ISSUE À PRÉCISER (cas absent de la spec)',
            ),
        ]

        codes = list(projets)
        for i, c in enumerate(cas):
            reference = c['reference']
            if reference.startswith('AMI'):
                type_dossier = Dossier.Type.AMI
            elif reference.startswith('EMPL'):
                type_dossier = Dossier.Type.OFFRE_EMPLOI
            else:
                type_dossier = Dossier.Type.APPEL_OFFRES

            def date_ou_none(decalage):
                return None if decalage is None else aujourdhui + jours(days=decalage)

            dossier, cree = Dossier.objects.get_or_create(
                projet=projets[codes[i % len(codes)]],
                reference=reference,
                defaults=dict(
                    type=type_dossier,
                    intitule=c['intitule'],
                    date_publication=date_ou_none(c['publication']),
                    date_expiration=date_ou_none(c['expiration']),
                    date_fin_evaluation=date_ou_none(c['fin_evaluation']),
                    responsable=responsables[i % len(responsables)],
                    auteur=admin,
                    observations=c['note'],
                ),
            )

            if cree:
                for numero, (envoi, reaction, issue, motif) in enumerate(c['soumissions'], start=1):
                    Soumission.objects.create(
                        dossier=dossier,
                        numero=numero,
                        date_envoi=aujourdhui - jours(days=envoi),
                        date_reaction=(
                            None if reaction is None else aujourdhui - jours(days=reaction)
                        ),
                        issue=issue,
                        motif_rejet=motif,
                        auteur=coordination,
                    )

        self.stdout.write(self.style.SUCCESS(
            f'Jeu de démonstration créé : {len(projets)} projets, '
            f'{Utilisateur.objects.count()} utilisateurs, {len(cas)} dossiers, '
            f'{Soumission.objects.count()} soumissions.'
        ))
        self.stdout.write(f'Mot de passe de tous les comptes de démonstration : {MOT_DE_PASSE_DEMO}')
