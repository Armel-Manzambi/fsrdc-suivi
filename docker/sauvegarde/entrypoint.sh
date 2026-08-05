#!/bin/sh
# Planificateur des sauvegardes quotidiennes (§8).
#
# Image PostgreSQL Alpine : elle fournit pg_dump et psql à la version exacte du
# serveur. Utiliser un pg_dump d'une autre version produirait des archives que
# le serveur peut refuser de restaurer.
set -eu

HEURE="${HEURE_SAUVEGARDE:-02:00}"
HEURE_SEULE="${HEURE%%:*}"
MINUTE="${HEURE#*:}"

echo "Sauvegardes planifiées chaque jour à ${HEURE} (rétention ${RETENTION_JOURS:-30} jours)."

# .pgpass évite de placer le mot de passe dans la ligne de commande, où il
# serait visible de tout processus listant les commandes en cours.
echo "${POSTGRES_HOST:-db}:5432:*:${POSTGRES_USER}:${POSTGRES_PASSWORD}" > /root/.pgpass
chmod 600 /root/.pgpass

# crond (busybox) n'hérite pas de l'environnement : il est recopié pour la tâche.
printenv \
  | grep -E '^(POSTGRES_|DOSSIER_SAUVEGARDES|RETENTION_JOURS|TZ=)' \
  | sed 's/^/export /; s/=/="/; s/$/"/' \
  > /root/.env.sauvegarde
chmod 600 /root/.env.sauvegarde

mkdir -p /etc/crontabs
cat > /etc/crontabs/root <<EOF
${MINUTE} ${HEURE_SEULE} * * * . /root/.env.sauvegarde && /sauvegarder.sh >> /proc/1/fd/1 2>&1
EOF

# Une première sauvegarde immédiate : sans elle, un incident survenant avant la
# première nuit trouverait le dossier de sauvegardes vide.
if [ "${SAUVEGARDE_AU_DEMARRAGE:-oui}" = "oui" ]; then
  echo "Sauvegarde initiale…"
  /sauvegarder.sh || echo "AVERTISSEMENT : la sauvegarde initiale a échoué." >&2
fi

exec crond -f -l 8
