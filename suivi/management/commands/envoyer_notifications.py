"""
Envoi des notifications par e-mail (§7.2.1).

Commande destinée à une tâche planifiée quotidienne. Elle fait deux choses
dans le même passage :

1. les notifications immédiates, pour les dossiers **entrés** en alerte depuis
   le dernier passage ;
2. le résumé quotidien, adressé à chaque utilisateur concerné et à
   l'administrateur.

Une seule connexion SMTP est ouverte pour l'ensemble des envois : sur une
liaison lente (§8), rouvrir une connexion par message multiplierait la durée
d'exécution.
"""

from django.core.mail import get_connection
from django.core.management.base import BaseCommand
from django.utils import timezone

from suivi import notifications


class Command(BaseCommand):
    help = "Envoie les alertes et le résumé quotidien par e-mail (§7.2.1)."

    def add_arguments(self, parseur):
        parseur.add_argument(
            '--resume-seulement', action='store_true',
            help="N'envoyer que le résumé quotidien.",
        )
        parseur.add_argument(
            '--alertes-seulement', action='store_true',
            help="N'envoyer que les notifications immédiates de passage en alerte.",
        )

    def handle(self, *args, **options):
        aujourdhui = timezone.localdate()
        connexion = get_connection()
        connexion.open()

        try:
            alertes = resume = 0

            if not options['resume_seulement']:
                alertes = notifications.notifier_nouvelles_alertes(
                    aujourdhui=aujourdhui, connexion=connexion
                )
            if not options['alertes_seulement']:
                resume = notifications.envoyer_resume_quotidien(
                    aujourdhui=aujourdhui, connexion=connexion
                )
        finally:
            connexion.close()

        self.stdout.write(self.style.SUCCESS(
            f'Notifications du {aujourdhui:%d/%m/%Y} : '
            f'{alertes} alerte(s) immédiate(s), {resume} message(s) de résumé.'
        ))
