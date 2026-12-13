# Bizonyítékok

A szöveges fájlokat a `sh dev <parancs>` írta (`.local/evidence/`); csak a terminál színkódjait vettem
ki belőlük. A fejlécük tartalmazza a parancsot, az időpontot és a commitot. Az időpontok UTC-ben
értendők. Kivétel a `gitops-log.txt` (`git log` kimenete) és az `alapkep-osszevetes.txt` (két
Trivy-futás összesítője).

**Tiszta környezet:** a lenti futás új könyvtárba készült friss klónból indult, a korábbi labor, a
kötetek és az eszköz-gyorsítótár törlése után. A Docker image-gyorsítótára megmaradt.

| Fájl | Mit igazol |
|---|---|
| [check.txt](check.txt) | lint, típusok, titokkeresés, manifestek, riasztási szabályok, OpenTofu, workflow-k |
| [test.txt](test.txt) | egység- és integrációs tesztek, lefedettség |
| [compose.txt](compose.txt) | felhasználói folyamatok a Compose-környezetben |
| [scan.txt](scan.txt), [sbom.cdx.json](sbom.cdx.json) | sérülékenységi kapu és CycloneDX SBOM |
| [alapkep-osszevetes.txt](alapkep-osszevetes.txt) | miért Alpine az alapkép |
| [up.txt](up.txt) | teljes telepítés a nulláról, e2e mindkét környezetben |
| [release.txt](release.txt), [promote.txt](promote.txt), [rollback.txt](rollback.txt) | verzióváltás, előléptetés és visszaállítás |
| [gitops-log.txt](gitops-log.txt) | a kívánt állapot Git-története a próbák után |
| [drill-isolation.txt](drill-isolation.txt) | környezetek elkülönítése, jogosultságok, titkok |
| [drill-crash.txt](drill-crash.txt) | a worker SIGKILL-je feldolgozás közben |
| [drill-drift.txt](drill-drift.txt) | kézi módosítás automatikus visszaállítása |
| [drill-badrelease.txt](drill-badrelease.txt) | összeomló kiadás folyamatos forgalom alatt, majd revert |
| [drill-restore.txt](drill-restore.txt) | teljes kötetvesztés és visszaállítás, RPO, RTO |
| [drill-alert.txt](drill-alert.txt) | élő riasztás megszólalása és megszűnése |
| [load.txt](load.txt) | terhelés és a mért SLI-k |

A képek (`img/`) ugyanezen a napon, egy korábbi laborfutásból származnak: a dashboardok a próbák és a
150 mp-es production-terhelés alatt, az alkalmazás felülete a Compose-környezetben.
