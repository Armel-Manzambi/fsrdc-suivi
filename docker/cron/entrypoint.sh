#!/bin/sh
# Planificateur des notifications quotidiennes (§7.2.1).
#
# Un conteneur dédié plutôt qu'un cron dans le conteneur web : le service web
# peut être redémarré ou dupliqué sans qu'on se demande lequel des exemplaires
# enverrait les courriels — et donc sans risque d'envoi en double.
set -e

HEURE="${HEURE_ENVOI_RESUME_QUOTIDIEN:-07:00}"
HEURE_SEULE="${HEURE%%:*}"
MINUTE="${HEURE#*:}"

echo "Notifications planifiées chaque jour à ${HEURE} (fuseau ${TZ:-Africa/Kinshasa})."

# cron n'hérite pas de l'environnement du conteneur : la configuration est
# recopiée dans un fichier que la tâche source au moment de s'exécuter.
printenv \
  | grep -E '^(DJANGO_|DATABASE_|EMAIL_|DEFAULT_FROM_EMAIL|NOTIFICATIONS_|DELAI_|PREAVIS_|SITE_PUBLIC_|TZ=)' \
  | sed 's/^/export /; s/=/="/; s/$/"/' \
  > /app/.env.cron
chmod 600 /app/.env.cron

# Synchronisation avec le site institutionnel : toutes les N heures.
INTERVALLE="${SITE_PUBLIC_INTERVALLE_HEURES:-5}"
echo "Relevé des offres publiées toutes les ${INTERVALLE} heures."

# La sortie est redirigée vers le pid 1 pour apparaître dans `docker logs`.
# `--silencieux-si-injoignable` : une coupure réseau ne doit pas faire échouer
# la tâche planifiée, la synchronisation reprendra au passage suivant.
cat > /etc/cron.d/notifications <<EOF
SHELL=/bin/sh
${MINUTE} ${HEURE_SEULE} * * * root . /app/.env.cron && cd /app && python manage.py envoyer_notifications > /proc/1/fd/1 2>&1
7 */${INTERVALLE} * * * root . /app/.env.cron && cd /app && python manage.py synchroniser_site --silencieux-si-injoignable > /proc/1/fd/1 2>&1
EOF
chmod 0644 /etc/cron.d/notifications

exec cron -f -L 2
