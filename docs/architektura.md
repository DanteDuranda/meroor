# Architektúra

```mermaid
flowchart LR
  U[Felhasználó] -->|CSV, jelentés| API[API és felület<br/>FastAPI]
  API -->|import sorba| DB[(PostgreSQL<br/>adat és feladatsor)]
  W[Worker] -->|bérel, ment, lezár| DB
  B[Mentés<br/>CronJob] --> DB
  B --> V[(Mentéskötet)]
  P[Prometheus] -->|9100| API & W
  A[Alloy] -->|naplók| L[Loki]
  G[Grafana] --> P & L
```

Az API és a worker ugyanaz az image két indítási paranccsal, így mindig azonos verziójú kóddal és
sémával dolgoznak.

## Egy import útja

```mermaid
stateDiagram-v2
  [*] --> queued: feltöltés
  queued --> processing: bérlet (30 mp)
  processing --> completed: adat mentve
  processing --> rejected: hibás sorok
  processing --> queued: váratlan hiba, várakozással
  processing --> processing: lejárt bérlet, másik worker
  processing --> failed: 3 sikertelen próbálkozás
  failed --> queued: kézi újrapróbálás
```

Három szabály védi az adatot ([jobs.py](../src/meroor/jobs.py)):

1. **Egy tranzakció.** A mérések, a napi összegek, a rendellenességek és a lezárás együtt
   érvényesülnek, vagy egyik sem.
2. **Bérlet.** A feladatot `FOR UPDATE SKIP LOCKED` osztja ki, ezért két worker nem kapja meg
   ugyanazt. Ha a worker meghal, a bérlet lejárta után más veszi át.
3. **Kerítő (fencing) token.** A lezárás csak a saját próbálkozás sorszámával sikerül. Ha egy
   lassú worker a bérlete lejárta után ébred fel, az írása visszagördül.

A legnagyobb megengedett fájl (50 000 sor) feldolgozása a fejlesztői gépen 2,5 mp volt, a bérlet
ennek tizenkétszerese.

## Számítás

A mérőállás göngyölt érték, a fogyasztás két leolvasás különbsége. Az éjfélen átnyúló szakaszt az
eltelt idő arányában osztjuk szét, budapesti naptári napokra. A számítás UTC-ben történik, ezért a
23 és 25 órás (óraátállításos) napok is helyesek ([analysis.py](../src/meroor/analysis.py)).

| Rendellenesség | Szabály |
|---|---|
| kiugró fogyasztás | több mint 3× az előző legfeljebb 7 nap mediánja (legalább 3 nap kell), és több mint 1 kWh-val nagyobb |
| adathiány | több mint 48 óra két leolvasás között |
| csökkenő mérőállás | mérőcsere vagy hibás leolvasás; a szakasz fogyasztását nem becsüljük |

## Környezetek

| | staging | production |
|---|---|---|
| névtér | `meroor-staging` | `meroor-production` |
| API / worker példány | 1 / 1 | 2 / 2 |
| ütemezett mentés | 6 óránként | 30 percenként |
| adatbázis, kötetek, jelszó | saját | saját |

Az elkülönítést névtér, erőforráskvóta, NetworkPolicy (alapból minden tiltott), `restricted`
Pod-biztonsági szint és külön véletlen jelszó adja. Ugyanaz a fürt futtatja mindkettőt. Éles
üzemben a productionnek külön fürt kellene.

## Kiadás

```mermaid
flowchart LR
  C[Commit] --> T[Ellenőrzések és tesztek] --> I[Image] --> S{Sérülékenységi<br/>kapu, SBOM} --> R[(Registry<br/>digest)]
  R --> GS[Git: staging<br/>release.yaml] --> AS[Argo CD] --> E[e2e a stagingen]
  E -->|előléptetés, ugyanaz a digest| GP[Git: production<br/>release.yaml] --> AP[Argo CD]
```

Egy környezet szinkronja hullámokban halad, és egy hulláma csak az előző sikere után indul:
adatbázis → mentés → migráció → API és worker.

A folyamat két helyen fut, azonos charttal:

- **Labor** (`sh dev`): helyi registry, és a klaszter melletti Git-szerver. Nem kell hozzá
  GitHub-fiók vagy token, így bárki reprodukálhatja.
- **GitHub**: a `main` ágon a CI a GHCR-be tölt, és a `deploy/envs/staging/release.yaml` fájlt
  commitolja. Argo CD-t ehhez így lehet kötni:
  `GITOPS_REPO_URL=https://github.com/<tulajdonos>/<repo>.git sh dev up`. Ehhez nyilvános
  repository és package kell, és már kiadott verzió mindkét környezetben.
