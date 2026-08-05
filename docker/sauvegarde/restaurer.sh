#!/bin/sh
# Restauration d'une sauvegarde (§8).
#
#   docker compose exec sauvegarde /restaurer.sh /sauvegardes/fsrdc_2026-08-05_02h00.sql.gz
#
# Opération destructive : elle remplace le contenu de la base. Une confirmation
# explicite est demandée, sauf si FORCER=oui est passé (pour le test périodique
# de restauration, qui doit pouvoir tourner sans intervention).
set -eu

ARCHIVE="${1:-}"

if [ -z "${ARCHIVE}" ]; then
  echo "Usage : restaurer.sh <archive.sql.gz>" >&2
  echo >&2
  echo "Sauvegardes disponibles :" >&2
  find "${DOSSIER_SAUVEGARDES:-/sauvegardes}" -name 'fsrdc_*.sql.gz' -type f \
    -exec ls -lh {} \; 2>/dev/null | sort -k9 >&2 || echo "  (aucune)" >&2
  exit 1
fi

if [ ! -f "${ARCHIVE}" ]; then
  echo "Archive introuvable : ${ARCHIVE}" >&2
  exit 1
fi

if ! gzip -t "${ARCHIVE}"; then
  echo "Archive illisible ou corrompue : ${ARCHIVE}" >&2
  echo "N'allez pas plus loin : restaurer depuis ce fichier détruirait les" >&2
  echo "données actuelles sans les remplacer par des données valides." >&2
  exit 1
fi

echo "Archive     : ${ARCHIVE}"
echo "Taille      : $(du -h "${ARCHIVE}" | cut -f1)"
echo "Base cible  : ${POSTGRES_DB} sur ${POSTGRES_HOST:-db}"
echo

if [ "${FORCER:-non}" != "oui" ]; then
  echo "ATTENTION : cette opération remplace le contenu actuel de la base."
  printf 'Taper « restaurer » pour confirmer : '
  read -r REPONSE
  if [ "${REPONSE}" != "restaurer" ]; then
    echo "Restauration annulée. Rien n'a été modifié."
    exit 1
  fi
fi

# Filet de sécurité : on sauvegarde l'état actuel avant de l'écraser. Si
# l'archive s'avère inexploitable, on peut revenir en arrière.
FILET="${DOSSIER_SAUVEGARDES:-/sauvegardes}/avant_restauration_$(date +%Y-%m-%d_%Hh%M).sql.gz"
echo "Sauvegarde de l'état actuel vers ${FILET}…"
pg_dump --host="${POSTGRES_HOST:-db}" --username="${POSTGRES_USER}" \
        --dbname="${POSTGRES_DB}" --clean --if-exists --no-owner --no-privileges \
  | gzip -9 > "${FILET}"

echo "Restauration en cours…"
gunzip -c "${ARCHIVE}" | psql \
  --host="${POSTGRES_HOST:-db}" \
  --username="${POSTGRES_USER}" \
  --dbname="${POSTGRES_DB}" \
  --set ON_ERROR_STOP=on \
  --quiet

echo
echo "Restauration terminée."
echo "État précédent conservé dans ${FILET}."
echo
echo "À faire maintenant :"
echo "  1. redémarrer le service web    : docker compose restart web"
echo "  2. vérifier une fiche de dossier et le tableau de bord"
echo "  3. restaurer les pièces jointes si l'archive media correspondante existe :"
echo "     tar -xzf /sauvegardes/fsrdc_media_<horodatage>.tar.gz -C /media"
