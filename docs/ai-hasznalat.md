# AI-használat

**Eszköz:** Claude Code (Claude Opus 5.5). **Szerepe:** a kódot, a konfigurációt, a próbákat és a
dokumentáció szövegét az AI írta, és ő futtatta az ellenőrzéseket is a saját gépemen. A commitok
`Co-Authored-By` sora is ezt jelzi.

**Titkok:** valódi hozzáférési adat nem került az AI-hoz. A labor jelszavait a klaszterben generálja
az OpenTofu. A jelszócsere próbájánál csak az értékek hash-e jelent meg a kimenetben.

**Elv:** egy javaslat attól még nem elfogadott, hogy lefut vagy zöld. Az alábbi esetekben a konkrét
ellenőrzés döntött.

## Elvetett vagy javított AI-javaslatok

| Első változat | Mi mutatta meg a hibát | Javítás |
|---|---|---|
| Csak olvasható gyökérfájlrendszer, írható `/tmp` nélkül. 54 teszt és 4 e2e-próba zöld volt. | Egy 2,2 MB-os fájl kézi feltöltése 400-as hibát adott: 1 MB fölött a szerver ideiglenes fájlt ír. | Korlátos méretű `/tmp`, és új e2e-teszt (`test_upload_larger_than_the_in_memory_buffer`), amely a régi beállítással elbukik. |
| `USER 10001:10001` az image-ben, a chartban csak `runAsNonRoot`. | Az isolation próba átment, de a kiírt azonosítóban `gid=0(root)` állt. | Kifejezett `runAsGroup` a chartban, és a próba a csoportot is ellenőrzi. |
| Drift-próba: a törölt Service után az első sikeres válaszig mért. | Az eredmény 0,0 mp volt, ami túl jó: a kérés még a régi útvonalon ment át. | A próba az új Service azonosítóját várja meg; így már néhány másodperc. |
| Restore-próba: „az API nem kész” ellenőrzése időtúllépéssel. | Kódolvasás: a feltétel akkor is teljesült volna, ha az API késznek mondja magát. | A próba a tényleges 503-as választ és annak okát követeli meg. |
| Izolációs próba: bármilyen hálózati hiba „tiltásnak” számított. | Kódolvasás: egy elgépelt gépnév névfeloldási hibája is sikernek látszott volna. | Csak az időtúllépés fogadható el, és egy engedélyezett út a kontroll. |
| `python:3.14-slim` alapkép. | A kapu átengedte, de a teljes lista 192 sérülékenységet mutatott (47 HIGH, javítás nélkül). | Alpine alap: 0 találat, a tesztek változtatás nélkül zöldek ([összevetés](../evidence/alapkep-osszevetes.txt)). |
| Jelszócsere a Secret újragenerálásával. | Átgondolás: a PostgreSQL a jelszót csak az első induláskor olvassa be, ezért a csere kiesést okozna. | `sh dev rotate`, amely a szerepkört is frissíti; kipróbálva, e2e-vel. |

## Elfogadott javaslat, ellenőrzéssel

**PostgreSQL-alapú feladatsor bérlettel és kerítő tokennel.** Az elfogadás feltétele az volt, hogy a
párhuzamossági és összeomlási állítások tesztelhetők legyenek:

- 6 szál 12 feladatot kér: mind a 12 kiosztva, egyik sem kétszer
  (`test_parallel_workers_never_share_a_job`);
- a megkésett worker írása visszagördül (`test_late_worker_cannot_overwrite_the_result`);
- élő klaszteren, SIGKILL után 50 000 mérés pontosan egyszer szerepel
  ([drill-crash.txt](../evidence/drill-crash.txt)).

## Tanulság

A hibák többségét nem a zöld teszt fogta meg, hanem a kiírt nyers érték: a `gid=0`, a `0,0 mp`, a
teljes sérülékenységi lista. Ezért a próbák a mért értéket is kiírják, nem csak azt, hogy PASS.
