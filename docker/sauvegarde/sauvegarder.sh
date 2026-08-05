#!/bin/sh
# Sauvegarde de la base et des pièces jointes (§8).
#
# Exécuté chaque nuit par le service « sauvegarde ». Peut aussi être lancé à la
# main pour une sauvegarde ponctuelle avant une opération sensible :
#   docker compose exec sauvegarde /sauvegarder.sh
set -eu

DESTINATION="${DOSSIER_SAUVEGARDES:-/sauvegardes}"
RETENTION="${RETENTION_JOURS:-30}"
HORODATAGE=$(date +%Y-%m-%d_%Hh%M)
ARCHIVE="${DESTINATION}/fsrdc_${HORODATAGE}.sql.gz"

mkdir -p "${DESTINATION}"

echo "[$(date '+%d/%m/%Y %H:%M')] Sauvegarde en cours vers ${ARCHIVE}"

# --clean --if-exists : le fichier restaure une base existante sans exiger
# qu'elle soit vide au préalable.
# On écrit d'abord dans un fichier temporaire : une sauvegarde interrompue ne
# doit pas laisser une archive tronquée qui *ressemble* à une sauvegarde valide.
if ! pg_dump \
      --host="${POSTGRES_HOST:-db}" \
      --username="${POSTGRES_USER}" \
      --dbname="${POSTGRES_DB}" \
      --clean --if-exists --no-owner --no-privileges \
    | gzip -9 > "${ARCHIVE}.partiel"; then
  echo "ÉCHEC : pg_dump n'a pas abouti. Aucune archive produite." >&2
  rm -f "${ARCHIVE}.partiel"
  exit 1
fi

# Vérification immédiate : une archive gzip illisible est une sauvegarde qui
# n'existe pas. Mieux vaut le découvrir maintenant que le jour du sinistre.
if ! gzip -t "${ARCHIVE}.partiel"; then
  echo "ÉCHEC : l'archive produite est illisible. Sauvegarde abandonnée." >&2
  rm -f "${ARCHIVE}.partiel"
  exit 1
fi

mv "${ARCHIVE}.partiel" "${ARCHIVE}"
TAILLE=$(du -h "${ARCHIVE}" | cut -f1)
echo "[$(date '+%d/%m/%Y %H:%M')] Sauvegarde terminée : ${ARCHIVE} (${TAILLE})"

# Pièces jointes : le dump SQL ne contient que les chemins, pas les fichiers.
# Restaurer la base sans elles laisserait des dossiers aux pièces manquantes.
if [ -d /media ] && [ -n "$(ls -A /media 2>/dev/null)" ]; then
  ARCHIVE_MEDIA="${DESTINATION}/fsrdc_media_${HORODATAGE}.tar.gz"
  tar -czf "${ARCHIVE_MEDIA}" -C /media . \
    && echo "Pièces jointes sauvegardées : ${ARCHIVE_MEDIA} ($(du -h "${ARCHIVE_MEDIA}" | cut -f1))"
fi

# Purge des archives au-delà de la rétention.
SUPPRIMEES=$(find "${DESTINATION}" -name 'fsrdc_*.gz' -type f -mtime "+${RETENTION}" -print -delete | wc -l)
if [ "${SUPPRIMEES}" -gt 0 ]; then
  echo "${SUPPRIMEES} archive(s) de plus de ${RETENTION} jours supprimée(s)."
fi

echo "Archives disponibles : $(find "${DESTINATION}" -name 'fsrdc_*.sql.gz' | wc -l)"
