#!/bin/sh
# Test de la procédure de restauration (§8 : « procédure documentée et testée »).
#
#   docker compose exec sauvegarde /tester_restauration.sh
#
# Une sauvegarde qu'on n'a jamais restaurée n'est pas une sauvegarde : c'est une
# hypothèse. Ce script la vérifie **sans toucher à la base de production** : la
# dernière archive est restaurée dans une base temporaire, dont on compare le
# contenu à l'original, puis qui est supprimée.
#
# À exécuter après chaque mise à jour, et au moins une fois par trimestre.
set -eu

DESTINATION="${DOSSIER_SAUVEGARDES:-/sauvegardes}"
HOTE="${POSTGRES_HOST:-db}"
BASE_TEST="test_restauration_$(date +%s)"

ARCHIVE=$(find "${DESTINATION}" -name 'fsrdc_*.sql.gz' -type f | sort | tail -1)
if [ -z "${ARCHIVE}" ]; then
  echo "ÉCHEC : aucune sauvegarde trouvée dans ${DESTINATION}." >&2
  exit 1
fi

echo "Archive testée : ${ARCHIVE}"
echo "Base temporaire : ${BASE_TEST}"
echo

nettoyer() {
  psql --host="${HOTE}" --username="${POSTGRES_USER}" --dbname=postgres \
       --quiet --command="DROP DATABASE IF EXISTS ${BASE_TEST};" >/dev/null 2>&1 || true
}
trap nettoyer EXIT

echo "1/4 Création de la base temporaire…"
psql --host="${HOTE}" --username="${POSTGRES_USER}" --dbname=postgres \
     --set ON_ERROR_STOP=on --quiet --command="CREATE DATABASE ${BASE_TEST};"

echo "2/4 Restauration de l'archive…"
if ! gunzip -c "${ARCHIVE}" | psql --host="${HOTE}" --username="${POSTGRES_USER}" \
       --dbname="${BASE_TEST}" --set ON_ERROR_STOP=on --quiet; then
  echo >&2
  echo "ÉCHEC : l'archive ne se restaure pas. Cette sauvegarde est inutilisable." >&2
  exit 1
fi

echo "3/4 Comparaison du contenu…"
compter() {
  psql --host="${HOTE}" --username="${POSTGRES_USER}" --dbname="$1" \
       --tuples-only --no-align --command="SELECT count(*) FROM $2;" 2>/dev/null || echo "erreur"
}

ECARTS=0
for TABLE in suivi_dossier suivi_soumission suivi_projet suivi_evenementdossier comptes_utilisateur; do
  ORIGINE=$(compter "${POSTGRES_DB}" "${TABLE}")
  COPIE=$(compter "${BASE_TEST}" "${TABLE}")
  if [ "${ORIGINE}" = "${COPIE}" ]; then
    printf '  %-28s %s lignes — identique\n' "${TABLE}" "${COPIE}"
  else
    printf '  %-28s origine=%s restauré=%s — ÉCART\n' "${TABLE}" "${ORIGINE}" "${COPIE}" >&2
    ECARTS=$((ECARTS + 1))
  fi
done

echo "4/4 Suppression de la base temporaire…"

echo
if [ "${ECARTS}" -gt 0 ]; then
  echo "ÉCHEC : ${ECARTS} table(s) ne correspondent pas." >&2
  echo "La sauvegarde est incomplète ou l'archive est plus ancienne que prévu." >&2
  exit 1
fi

echo "SUCCÈS : la sauvegarde du $(basename "${ARCHIVE}") est restaurable et complète."
echo "Date du test : $(date '+%d/%m/%Y %H:%M'). À consigner dans le registre d'exploitation."
