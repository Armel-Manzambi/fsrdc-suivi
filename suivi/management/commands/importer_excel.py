"""
Import du classeur Excel existant (§7.2.7).

Commande à exécuter une fois, avec rapport des lignes rejetées et de leurs
motifs. L'import est **transactionnel** : en cas d'anomalie bloquante, rien
n'est écrit, plutôt que de laisser une base à moitié reprise.

Le classeur archive les cycles de soumission précédents en texte libre dans la
colonne « Historique des soumissions ». Ce texte est analysé pour reconstituer
de vraies lignes Soumission ; les fragments non reconnus sont signalés dans le
rapport et conservés dans les observations, jamais perdus silencieusement.

Les mots de passe du classeur, stockés en clair, ne sont **jamais** repris :
les comptes sont créés sans mot de passe utilisable et l'administrateur les
initialise depuis l'application.
"""

import datetime
import re
import unicodedata

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from suivi.models import Dossier, Projet, Soumission, UtilisateurProjet

FEUILLE_SUIVI = 'Suivi'
FEUILLE_LISTES = 'Listes'
FEUILLE_UTILISATEURS = 'Utilisateurs'

LIGNE_ENTETES = 4
PREMIERE_LIGNE = 5

# Colonnes de la feuille « Suivi » (1-indexées, comme openpyxl).
COL = {
    'projet': 2, 'type': 3, 'intitule': 4, 'reference': 5,
    'publication': 6, 'expiration': 7, 'fin_evaluation': 8,
    'envoi': 9, 'reaction': 10, 'issue': 11, 'numero': 12,
    'motif': 13, 'historique': 14, 'observations': 18,
}

# Un cycle d'historique, tel que produit par la macro :
# « Soumission n°1 : envoyee le 05/07/2026, rejetee le 23/07/2026 - Motif… »
#
# Le motif court jusqu'au cycle suivant (ou la fin du texte) : il peut contenir
# des points-virgules et des retours à la ligne, ce qui interdit de découper le
# champ sur un séparateur avant de l'analyser.
MOTIF_HISTORIQUE = re.compile(
    r'Soumission\s*n[°o]?\s*(?P<numero>\d+)\s*:\s*'
    r'envoy\w*\s+le\s+(?P<envoi>\d{2}/\d{2}/\d{4})'
    r'(?:\s*,\s*(?P<issue>\w+)\s+le\s+(?P<reaction>\d{2}/\d{2}/\d{4}))?'
    r'(?:\s*-\s*(?P<motif>.*?))?'
    r'(?=\s*Soumission\s*n[°o]?\s*\d|\Z)',
    re.IGNORECASE | re.DOTALL,
)


def sans_accents(valeur):
    """Comparaison insensible aux accents : le classeur mélange les deux formes."""
    if valeur is None:
        return ''
    texte = unicodedata.normalize('NFD', str(valeur))
    return ''.join(c for c in texte if unicodedata.category(c) != 'Mn').strip().lower()


TYPES = {
    "appel d'offres": Dossier.Type.APPEL_OFFRES,
    'appel d offres': Dossier.Type.APPEL_OFFRES,
    "offre d'emploi": Dossier.Type.OFFRE_EMPLOI,
    'offre d emploi': Dossier.Type.OFFRE_EMPLOI,
    'ami': Dossier.Type.AMI,
    'consultation': Dossier.Type.CONSULTATION,
    'autre': Dossier.Type.AUTRE,
}

ISSUES = {
    'validee': Dossier.Issue.VALIDE,
    'valide': Dossier.Issue.VALIDE,
    'rejetee': Dossier.Issue.REJETE,
    'rejete': Dossier.Issue.REJETE,
    'observations': Dossier.Issue.OBSERVATIONS,
    'validee avec observations': Dossier.Issue.OBSERVATIONS,
}

# Profils de la feuille « Utilisateurs » : ADMIN, TOUS, ou un sigle de projet.
PROFILS_PORTEE_TOTALE = {'admin', 'tous'}


def lire_date(valeur):
    """Accepte les dates Excel natives et les chaînes jj/mm/aaaa."""
    if valeur is None or valeur == '':
        return None
    if isinstance(valeur, datetime.datetime):
        return valeur.date()
    if isinstance(valeur, datetime.date):
        return valeur
    texte = str(valeur).strip()
    for format_date in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
        try:
            return datetime.datetime.strptime(texte, format_date).date()
        except ValueError:
            continue
    raise ValueError(f'date illisible : « {texte} »')


def analyser_historique(texte):
    """
    Reconstitue les soumissions archivées en texte libre.

    Renvoie (soumissions, fragments_non_reconnus).
    """
    if not texte:
        return [], []

    texte = str(texte)
    soumissions, non_reconnus = [], []
    position = 0

    for correspondance in MOTIF_HISTORIQUE.finditer(texte):
        # Tout ce qui précède un cycle reconnu et n'en fait pas partie est du
        # texte que l'on ne sait pas interpréter : il doit être signalé.
        avant = texte[position:correspondance.start()].strip()
        if avant:
            non_reconnus.append(avant)
        position = correspondance.end()

        try:
            envoi = lire_date(correspondance.group('envoi'))
            reaction = (
                lire_date(correspondance.group('reaction'))
                if correspondance.group('reaction') else None
            )
        except ValueError:
            non_reconnus.append(correspondance.group(0).strip())
            continue

        soumissions.append({
            'numero': int(correspondance.group('numero')),
            'date_envoi': envoi,
            'date_reaction': reaction,
            'issue': ISSUES.get(sans_accents(correspondance.group('issue'))),
            'motif_rejet': (correspondance.group('motif') or '').strip(),
        })

    reste = texte[position:].strip()
    if reste:
        non_reconnus.append(reste)

    return soumissions, non_reconnus


class Command(BaseCommand):
    help = "Importe le classeur Excel de suivi des offres (§7.2.7)."

    def add_arguments(self, parseur):
        parseur.add_argument('fichier', help='Chemin du classeur .xlsm ou .xlsx')
        parseur.add_argument(
            '--auteur', required=True,
            help="E-mail du compte à qui attribuer les dossiers importés.",
        )
        parseur.add_argument(
            '--simulation', action='store_true',
            help="Analyse le fichier et affiche le rapport sans rien écrire.",
        )
        parseur.add_argument(
            '--importer-comptes', action='store_true',
            help="Crée aussi les comptes de la feuille « Utilisateurs », "
                 "sans mot de passe utilisable.",
        )

    def handle(self, *args, **options):
        try:
            import openpyxl
        except ImportError as erreur:  # pragma: no cover
            raise CommandError('openpyxl est requis pour importer le classeur.') from erreur

        Utilisateur = get_user_model()
        try:
            auteur = Utilisateur.objects.get(email=options['auteur'])
        except Utilisateur.DoesNotExist:
            raise CommandError(
                f"Aucun compte ne correspond à « {options['auteur']} ». "
                "Créez-le d'abord, ou indiquez un autre e-mail."
            )

        try:
            classeur = openpyxl.load_workbook(options['fichier'], data_only=True)
        except FileNotFoundError:
            raise CommandError(f"Fichier introuvable : {options['fichier']}")
        except Exception as erreur:
            raise CommandError(f'Classeur illisible : {erreur}')

        if FEUILLE_SUIVI not in classeur.sheetnames:
            raise CommandError(
                f'La feuille « {FEUILLE_SUIVI} » est absente du classeur. '
                f'Feuilles trouvées : {", ".join(classeur.sheetnames)}.'
            )

        self.rejets = []
        self.avertissements = []

        try:
            with transaction.atomic():
                projets = self._importer_projets(classeur)
                comptes = (
                    self._importer_comptes(classeur, projets)
                    if options['importer_comptes'] else 0
                )
                dossiers, soumissions = self._importer_dossiers(
                    classeur, projets, auteur
                )
                if options['simulation']:
                    raise _Simulation()
        except _Simulation:
            self._rapport(len(projets), 0, dossiers, soumissions, simulation=True)
            return

        self._rapport(len(projets), comptes, dossiers, soumissions, simulation=False)

    # --- Projets -----------------------------------------------------------

    def _importer_projets(self, classeur):
        """Reprend la feuille « Listes » ; à défaut, déduit des codes de la feuille Suivi."""
        projets = {}

        if FEUILLE_LISTES in classeur.sheetnames:
            feuille = classeur[FEUILLE_LISTES]
            for ligne in range(2, feuille.max_row + 1):
                code = feuille.cell(ligne, 1).value
                if not code or not str(code).strip():
                    continue
                code = str(code).strip()
                # Les lignes d'explication de la feuille sont longues et non des sigles.
                if len(code) > 20 or ' ' in code:
                    continue
                libelle = feuille.cell(ligne, 2).value or code
                projet, _ = Projet.objects.get_or_create(
                    code=code,
                    defaults={
                        'libelle': str(libelle).strip(),
                        'bailleur': 'Banque Africaine de Développement',
                    },
                )
                projets[code.lower()] = projet

        return projets

    # --- Comptes -----------------------------------------------------------

    def _importer_comptes(self, classeur, projets):
        if FEUILLE_UTILISATEURS not in classeur.sheetnames:
            self.avertissements.append(
                f'Feuille « {FEUILLE_UTILISATEURS} » absente : aucun compte importé.'
            )
            return 0

        Utilisateur = get_user_model()
        feuille = classeur[FEUILLE_UTILISATEURS]
        crees = 0

        for ligne in range(2, feuille.max_row + 1):
            login = feuille.cell(ligne, 1).value
            profil = feuille.cell(ligne, 3).value
            nom = feuille.cell(ligne, 4).value
            if not login:
                continue

            login = str(login).strip()
            profil_normalise = sans_accents(profil)
            email = f'{login}@fondsocial.cd'

            if profil_normalise == 'admin':
                role = Utilisateur.Role.ADMIN
            elif profil_normalise == 'tous':
                role = Utilisateur.Role.COORDINATION
            elif profil_normalise in projets:
                role = Utilisateur.Role.PROJET
            else:
                self.rejets.append(
                    (f'{FEUILLE_UTILISATEURS} ligne {ligne}',
                     f'profil « {profil} » inconnu : ni ADMIN, ni TOUS, ni un sigle de projet')
                )
                continue

            utilisateur, cree = Utilisateur.objects.get_or_create(
                email=email,
                defaults={
                    'nom_complet': str(nom).strip() if nom else login,
                    'role': role,
                    'is_staff': role == Utilisateur.Role.ADMIN,
                    'is_superuser': role == Utilisateur.Role.ADMIN,
                },
            )
            if cree:
                # Les mots de passe du classeur sont en clair : ils ne sont
                # jamais repris. Le compte reste inutilisable tant que
                # l'administrateur n'a pas défini un mot de passe.
                utilisateur.set_unusable_password()
                utilisateur.save()
                crees += 1

            if role == Utilisateur.Role.PROJET and profil_normalise in projets:
                UtilisateurProjet.objects.get_or_create(
                    utilisateur=utilisateur, projet=projets[profil_normalise]
                )

        if crees:
            self.avertissements.append(
                f'{crees} compte(s) créé(s) sans mot de passe : initialisez-les depuis '
                "l'écran « Utilisateurs » avant la mise en service."
            )
        return crees

    # --- Dossiers ----------------------------------------------------------

    def _importer_dossiers(self, classeur, projets, auteur):
        feuille = classeur[FEUILLE_SUIVI]
        dossiers_crees = 0
        soumissions_creees = 0

        for ligne in range(PREMIERE_LIGNE, feuille.max_row + 1):
            def cellule(nom):
                valeur = feuille.cell(ligne, COL[nom]).value
                return valeur.strip() if isinstance(valeur, str) else valeur

            reference = cellule('reference')
            intitule = cellule('intitule')
            code_projet = cellule('projet')

            # Ligne vide : fin des données ou trou dans le tableau.
            if not any([reference, intitule, code_projet]):
                continue

            if not reference:
                self.rejets.append((f'ligne {ligne}', 'référence absente'))
                continue
            if not intitule:
                self.rejets.append((f'ligne {ligne} ({reference})', 'intitulé absent'))
                continue

            projet = projets.get(sans_accents(code_projet))
            if projet is None:
                self.rejets.append(
                    (f'ligne {ligne} ({reference})',
                     f'projet « {code_projet} » absent de la feuille « {FEUILLE_LISTES} »')
                )
                continue

            type_dossier = TYPES.get(sans_accents(cellule('type')))
            if type_dossier is None:
                self.rejets.append(
                    (f'ligne {ligne} ({reference})', f'type « {cellule("type")} » non reconnu')
                )
                continue

            try:
                publication = lire_date(cellule('publication'))
                expiration = lire_date(cellule('expiration'))
                fin_evaluation = lire_date(cellule('fin_evaluation'))
                envoi = lire_date(cellule('envoi'))
                reaction = lire_date(cellule('reaction'))
            except ValueError as erreur:
                self.rejets.append((f'ligne {ligne} ({reference})', str(erreur)))
                continue

            if publication and expiration and expiration <= publication:
                self.rejets.append(
                    (f'ligne {ligne} ({reference})',
                     "date d'expiration antérieure ou égale à la date de publication")
                )
                continue

            if Dossier.objects.filter(projet=projet, reference=reference).exists():
                self.rejets.append(
                    (f'ligne {ligne} ({reference})',
                     f'déjà présent dans le projet {projet.code} : ligne ignorée')
                )
                continue

            observations = cellule('observations') or ''
            soumissions, non_reconnus = analyser_historique(cellule('historique'))
            if non_reconnus:
                self.avertissements.append(
                    f'ligne {ligne} ({reference}) : {len(non_reconnus)} fragment(s) '
                    "d'historique non reconnus, conservés dans les observations"
                )
                observations = '\n'.join(
                    filter(None, [observations, 'Historique non analysé :', *non_reconnus])
                )

            dossier = Dossier.objects.create(
                projet=projet,
                type=type_dossier,
                intitule=str(intitule),
                reference=str(reference),
                date_publication=publication,
                date_expiration=expiration,
                date_fin_evaluation=fin_evaluation,
                observations=observations,
                auteur=auteur,
            )
            dossiers_crees += 1

            # Cycles archivés dans la colonne « Historique ».
            numeros = set()
            for donnees in soumissions:
                if donnees['numero'] in numeros:
                    continue
                numeros.add(donnees['numero'])
                Soumission.objects.create(dossier=dossier, auteur=auteur, **donnees)
                soumissions_creees += 1

            # Soumission courante, portée par les colonnes I/J/K/L/M.
            if envoi:
                numero_courant = cellule('numero') or (max(numeros) + 1 if numeros else 1)
                try:
                    numero_courant = int(numero_courant)
                except (TypeError, ValueError):
                    numero_courant = (max(numeros) + 1) if numeros else 1

                if numero_courant in numeros:
                    self.avertissements.append(
                        f'ligne {ligne} ({reference}) : la soumission n°{numero_courant} '
                        "figure déjà dans l'historique ; la valeur courante a été renumérotée"
                    )
                    numero_courant = max(numeros) + 1

                if reaction and reaction < envoi:
                    self.rejets.append(
                        (f'ligne {ligne} ({reference})',
                         'date de réaction antérieure à la date d’envoi : soumission ignorée')
                    )
                else:
                    Soumission.objects.create(
                        dossier=dossier,
                        numero=numero_courant,
                        date_envoi=envoi,
                        date_reaction=reaction,
                        issue=ISSUES.get(sans_accents(cellule('issue'))),
                        motif_rejet=str(cellule('motif') or ''),
                        auteur=auteur,
                    )
                    soumissions_creees += 1

        return dossiers_crees, soumissions_creees

    # --- Rapport -----------------------------------------------------------

    def _rapport(self, projets, comptes, dossiers, soumissions, simulation):
        ecrire = self.stdout.write

        if simulation:
            ecrire(self.style.WARNING('SIMULATION — aucune donnée n’a été écrite.\n'))

        ecrire(self.style.SUCCESS('Import terminé.'))
        ecrire(f'  Projets      : {projets}')
        if comptes:
            ecrire(f'  Comptes      : {comptes}')
        ecrire(f'  Dossiers     : {dossiers}')
        ecrire(f'  Soumissions  : {soumissions}')

        if self.avertissements:
            ecrire(self.style.WARNING(f'\n{len(self.avertissements)} avertissement(s) :'))
            for message in self.avertissements:
                ecrire(f'  - {message}')

        if self.rejets:
            ecrire(self.style.ERROR(f'\n{len(self.rejets)} ligne(s) rejetée(s) :'))
            for origine, motif in self.rejets:
                ecrire(f'  - {origine} : {motif}')
        else:
            ecrire('\nAucune ligne rejetée.')


class _Simulation(Exception):
    """Interrompt la transaction pour annuler les écritures en mode simulation."""
