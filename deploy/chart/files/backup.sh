# Ideiglenes névre ír, ellenőriz, majd átnevez: félkész fájl nem látszik mentésnek.
# Üres adatbázisról nem készül mentés, különben kiszoríthatná a jó mentéseket a megőrzésből.
if [ "$(psql -At -c "SELECT to_regclass('imports') IS NULL")" = t ]; then
  echo "nincs meg sema, nincs mit menteni"
  exit 0
fi
target="/backup/meroor-$(date -u +%Y%m%dT%H%M%SZ).dump"
pg_dump --format=custom --file="$target.part"
pg_restore --list "$target.part" | grep -q "TABLE DATA public imports"
mv "$target.part" "$target"
sync
ls -1 /backup/meroor-*.dump | sort -r | tail -n +"$((KEEP + 1))" | xargs -r rm --
echo "mentes kesz: $target ($(wc -c < "$target") bajt)"
