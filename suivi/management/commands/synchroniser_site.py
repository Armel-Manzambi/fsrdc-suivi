"""
Synchronisation avec le site institutionnel.

Commande destinée à une tâche planifiée (toutes les 5 heures par défaut) :
elle relève les offres publiées sur le site et signale celles que le suivi ne
connaît pas encore.

Elle ne crée aucun dossier — le site ne connaît ni le projet ni la référence
interne. Voir `suivi/site_public.py` et DECISIONS.md.
"""

from django.core.management.base import BaseCommand, CommandError

from suivi import site_public


class Command(BaseCommand):
    help = "Relève les offres publiées sur le site institutionnel."

    def add_arguments(self, parseur):
        parseur.add_argument(
            '--silencieux-si-injoignable', action='store_true',
            help="Ne pas échouer si le site est injoignable — utile en tâche "
                 "planifiée, où une coupure réseau ne doit pas alerter.",
        )

    def handle(self, *args, **options):
        try:
            resultats = site_public.synchroniser()
        except site_public.SiteIndisponible as erreur:
            if options['silencieux_si_injoignable']:
                self.stdout.write(self.style.WARNING(f'Synchronisation reportée : {erreur}'))
                return
            raise CommandError(str(erreur))

        self.stdout.write(self.style.SUCCESS('Synchronisation terminée.'))
        self.stdout.write(f'  Nouvelles offres détectées : {resultats["nouvelles"]}')
        self.stdout.write(f'  Déjà connues               : {resultats["inchangees"]}')
        if resultats['divergences']:
            self.stdout.write(self.style.WARNING(
                f'  Divergences signalées      : {resultats["divergences"]}'
            ))
        if resultats['ignorees']:
            self.stdout.write(self.style.WARNING(
                f'  Entrées inexploitables     : {resultats["ignorees"]}'
            ))

        en_attente = site_public.offres_a_rattacher().count()
        if en_attente:
            self.stdout.write(
                f'\n{en_attente} offre(s) en attente de rattachement à un projet.'
            )
