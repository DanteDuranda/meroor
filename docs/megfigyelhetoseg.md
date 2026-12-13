# Megfigyelhetőség

## SLI és SLO

| SLI | Mérés | SLO (30 nap) | Miért ennyi |
|---|---|---|---|
| Elérhetőség | az `/api/*` kérések nem 5xx aránya | 99,5% | havi kb. 3,6 óra kiesésnek felel meg; a feltöltés később is elvégezhető |
| Késleltetés | 300 ms-on belüli `/api/*` válaszok aránya | 95% | a felület 3 mp-enként frissít, e fölött már érezhetően akadna |
| Feldolgozás | 30 mp-en belül, nem `failed` állapotban lezárt importok aránya | 99% | a felhasználó a képernyő előtt várja az eredményt |

Amit szándékosan így számolunk:

- Az **elutasított fájl jó esemény**: a felhasználó időben pontos választ kapott.
- A **4xx nem hiba** a szolgáltatás szempontjából, a health végpontok pedig nem számítanak
  forgalomnak.
- **Forgalom nélkül nincs érték**, nem pedig 100%. A szabályok ilyenkor `NaN`-t adnak, a dashboard
  „nincs forgalom” feliratot mutat.
- A példányok kéréseit összegezzük, nem az arányaikat átlagoljuk.

Mind a négy viselkedést teszt rögzíti: [rules.test.yml](../deploy/monitoring/files/rules.test.yml).

## Mért eredmények

150 mp mesterséges terhelés a productionön, 4 párhuzamos klienssel, minden tizedik kérés feltöltés.
Az aktuális számok: [evidence/load.txt](../evidence/load.txt).

![Production terhelés alatt](../evidence/img/dashboard-production-terheles.jpg)

A staging képén a próbák nyoma látszik. A sor kora a leállított worker miatt átlépi a 60 mp-es
küszöböt, a hibás kiadás három újraindulást okoz, a feldolgozási SLO pedig 97,74%-kal nem teljesül.
Az API elérhetősége közben 100% maradt, vagyis az API mutatói önmagukban nem jelezték volna a hibát.

![Staging a próbák alatt](../evidence/img/dashboard-staging-probak.jpg)

## Riasztások

| Riasztás | Feltétel | Miért kell |
|---|---|---|
| `ApiErrorBudgetFastBurn` | 5 perces és 1 órás hibaarány is > 7,2% | 14,4× ütem: 1 óra alatt a havi hibakeret 2%-a fogy el |
| `ApiErrorBudgetSlowBurn` | 30 perces és 6 órás hibaarány is > 3% | lassabb, de tartós romlás |
| `ApiUnavailable` | nincs kész API-példány | kérés nélkül az SLI vak |
| `DatabaseDown` | egyik API-példány sem éri el | a közös ok, nem a következmény |
| `ImportQueueStalled` | a legrégebbi nyitott import > 60 mp | halott worker; az API közben egészséges |
| `TelemetryMissing` | kevesebb mért példány, mint amennyi kellene | a felderítésből eltűnt példányról nem lenne `up=0` |
| `BackupTooOld` | 8 órája nincs sikeres ütemezett mentés | a rossz mentés csak visszaállításkor derülne ki |

A két időablak azt adja, hogy egy rövid tüske nem riaszt, a megszűnt hiba pedig gyorsan elnémul.
A teendők riasztásonként: [üzemeltetés](uzemeltetes.md).

## Metrikák és naplók

- A sor hosszát és korát **az API méri**, nem a worker: a worker halálakor épp ennek kell látszania.
- A metrikacímkékben útvonalsablon van (`/api/imports/{import_id}`), nem nyers URL, így a sorozatok
  száma korlátos.
- A metrikák a belső 9100-as porton érhetők el. A Service nem teszi ki őket, és a NetworkPolicy
  csak a monitoring névtérből engedi a lekérésüket.
- Minden napló egysoros JSON. A `request_id` a feltöltő kéréstől a worker utolsó soráig végigmegy,
  az `import_id` az egy importhoz tartozó sorokat köti össze. Grafanában például:

  ```logql
  {namespace="meroor-production"} | json | import_id="<azonosító>"
  ```
- Fájltartalom, jelszó és kapcsolati cím nem kerül naplóba.
- Megőrzés: metrika 15 nap, napló 72 óra.

Elosztott nyomkövetés nincs. Egyetlen aszinkron lépés van, amelyet a `request_id` is összeköt, így
egy további tárolót a rendszer mérete nem indokol.
