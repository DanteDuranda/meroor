# BACKUP_FILE üres: a legfrissebb mentés. Egyetlen tranzakció: hiba esetén minden marad a régiben.
file="${BACKUP_FILE:-$(ls -1 /backup/meroor-*.dump | sort | tail -n 1)}"
test -s "$file"
echo "visszaallitas innen: $file"
pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error --dbname="$PGDATABASE" "$file"
psql -v ON_ERROR_STOP=1 -At -c "SELECT 'importok: ' || count(*) FROM imports" \
  -c "SELECT 'meresek: ' || count(*) FROM readings"
