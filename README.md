# Mérőőr

Közüzemi mérőállások feldolgozója. A felhasználó CSV-fájlban tölti fel a mérőórák göngyölt
állásait, a rendszer a háttérben ellenőrzi őket, kiszámolja a napi fogyasztást, és jelzi a
rendellenességeket: kiugró fogyasztást, adathiányt, csökkenő mérőállást.

Az API, a háttér-worker és a PostgreSQL két elkülönített Kubernetes-környezetben (staging és
production) fut. A kívánt állapotot Git tárolja, az Argo CD tartja fenn.

![Napi fogyasztás egy kiugró nappal](evidence/img/felulet-jelentes.jpg)

## Indítás tiszta gépen

Kell: **Docker** (Compose v2) és egy POSIX shell (Linux, macOS, WSL2 vagy Git Bash). Minden más
eszköz rögzített verzióval egy konténerben fut. A laborhoz kb. 6 GB szabad memória és 10 GB lemez kell.

**Csak az alkalmazás, kb. 1 perc:**

```sh
cp .env.example .env
docker compose up --build --wait
```

Felület: <http://127.0.0.1:8000>. Próbafájlok: [`samples/`](samples/). Leállítás az adatokkal
együtt: `docker compose down --volumes`.

**Teljes Kubernetes-labor, kb. 5 perc:**

```sh
sh dev up          # klaszter, OpenTofu, Argo CD, monitoring, első kiadás, e2e-próba
sh dev drill all   # hat helyreállítási és biztonsági próba, kb. 8 perc
sh dev down        # minden törlése
```

| Cím | Mi ez |
|---|---|
| <http://127.0.0.1:8180> | staging |
| <http://127.0.0.1:8181> | production |
| <http://127.0.0.1:8182> | Grafana (olvasás bejelentkezés nélkül) |
| <http://127.0.0.1:8183> | Argo CD (`admin`, jelszó: lásd [üzemeltetés](docs/uzemeltetes.md#hozzaferes)) |
| <http://127.0.0.1:8184> | Prometheus |

`sh dev` paraméter nélkül kiírja az összes parancsot. A CI ugyanezeket futtatja.

## Felhasználói folyamatok

Mindegyiket automatikus próba igazolja a Compose-, a staging- és a production-környezetben is
([tests/e2e/test_flows.py](tests/e2e/test_flows.py)), a 4. kivételével, amelynek saját próbája van.

1. **Feltöltéstől a jelentésig.** CSV feltöltése → `várakozik` → `feldolgozás alatt` → `kész` →
   napi fogyasztás és rendellenességek mérőnként. Minta: `samples/november.csv`.
2. **Hibás fájl javítása.** A hibás fájlból semmi nem kerül be. A felhasználó egyszerre látja az
   összes hibát sorszámmal és okkal, javít, majd újra feltölt. Minta: `samples/hibas.csv`.
3. **Véletlen ismételt feltöltés.** Azonos tartalomnál a meglévő importot kapja vissza, az adat
   nem duplázódik.
4. **Helyreállás a worker összeomlása után.** Ha a worker feldolgozás közben meghal, a feladat
   bérlete 30 mp után lejár, és másik próbálkozás befejezi. Részleges adat nem marad. Három
   sikertelen próbálkozás után az import `meghiúsult`, és a felületen az **Újrapróbálás** gombbal
   indítható újra. Próba: `sh dev drill crash`.

## Hol található, ami az értékeléshez kell

| Terület | Megvalósítás | Bizonyíték |
|---|---|---|
| Rendszer, architektúra | [architektúra](docs/architektura.md), [döntések](docs/dontesek.md), `src/meroor/` | e2e-próbák |
| Helyi környezet | `compose.yaml`, `dev`, `tooling/` | [tiszta klónból indítás](evidence/up.txt) |
| Tesztek, CI | `tests/`, [ci.yml](.github/workflows/ci.yml) | [test.txt](evidence/test.txt), [compose.txt](evidence/compose.txt) |
| Artifact, biztonság, SBOM, titkok | `Dockerfile`, `sh dev scan`, [döntések](docs/dontesek.md#titkok) | [SBOM](evidence/sbom.cdx.json), [scan.txt](evidence/scan.txt), [isolation](evidence/drill-isolation.txt) |
| Telepítés, környezetek, rollback | `deploy/chart`, `deploy/envs` | [badrelease](evidence/drill-badrelease.txt) |
| CD/GitOps | `deploy/argocd`, [promote.yml](.github/workflows/promote.yml) | [drift](evidence/drill-drift.txt), [állapot-történet](evidence/gitops-log.txt) |
| IaC, konfigurációkezelés | `infra/`, [döntések](docs/dontesek.md#iac) | [up.txt](evidence/up.txt) |
| Megfigyelhetőség | `deploy/monitoring`, [SLI/SLO](docs/megfigyelhetoseg.md) | [alert](evidence/drill-alert.txt), [load](evidence/load.txt), [dashboardok](evidence/README.md) |
| Helyreállítás | [üzemeltetés](docs/uzemeltetes.md) | [restore](evidence/drill-restore.txt), [crash](evidence/drill-crash.txt) |
| AI-használat | [docs/ai-hasznalat.md](docs/ai-hasznalat.md) | a hivatkozott próbák |

## Könyvtárak

```text
src/meroor/        alkalmazás: API, worker, feldolgozás, SQL-migrációk, felület
tests/             unit (tiszta logika), integration (valódi PostgreSQL), e2e (futó környezet)
deploy/chart       egy környezet teljes leírása (Helm)
deploy/envs        környezeti eltérések (values.yaml) és a kiadott verzió (release.yaml)
deploy/argocd      Argo CD-projekt és Applicationök
deploy/monitoring  Prometheus, Loki, Alloy, Grafana, SLO-szabályok és tesztjeik
infra/             OpenTofu: névterek, kvóták, titkok, Argo CD
tooling/           eszközkonténer, laborvezérlő (lab.py), kind-konfiguráció
docs/, evidence/   dokumentáció és mért eredmények
```

## Ismert korlátok

- Egycsomópontos helyi klaszter: a csomópont kiesését nem éli túl, és a mentés is ugyanazon a
  gépen van. Éles üzemben a mentésnek másik helyre (például objektumtárolóba) kellene kerülnie.
- Nincs felhasználókezelés. A portok ezért csak a `127.0.0.1` címen érhetők el.
- Az SLO-k célértékek. A mért adatok rövid, mesterséges terhelésből származnak, nem 30 napos
  üzemből.
- A riasztások a Prometheusban és a Grafanában láthatók. Értesítést (Alertmanager) nem küldenek.
