# Üzemeltetés

Minden parancs a repository gyökeréből fut. `sh dev k ...` a labor `kubectl`-je.

## Kiadás, előléptetés, visszaállítás

```sh
sh dev release              # a HEAD commit: építés, kapu, registry, Git, staging, e2e
sh dev promote              # a stagingen futó image productionre
sh dev rollback production  # az utolsó kiadás git revertje, majd e2e
sh dev publish              # csak konfiguráció változott (deploy/)
sh dev status
```

A labor a nem commitolt módosításokat figyelmeztetéssel kihagyja.

**GitHubon:** a `main` ágra kerülő változás a teljes CI után automatikusan megjelenik a staging
`release.yaml` fájljában. Az előléptetés az *Actions → Előléptetés productionre* gombbal indul. A
visszaállítás `git revert <kiadási commit>` és push; a csak `release.yaml` fájlt érintő commit nem
indít új kiadást.

**Mi történik hibás kiadáskor?** Az új példány nem lesz kész, ezért a régi marad forgalomban, és az
előléptetés is elutasítja. A próba alatt a kliens egyetlen hibás választ sem kapott
([eredmény](../evidence/drill-badrelease.txt)).

<a id="mentes"></a>
## Mentés és visszaállítás

Mentés készül ütemezve, minden kiadás migrációja előtt, és kézzel (`sh dev backup <környezet>`). A
mentés ideiglenes névre íródik, a tartalomjegyzékét ellenőrizzük, és csak utána kapja meg a végleges
nevét. Üres adatbázisról nem készül mentés, hogy egy adatvesztés ne szoríthassa ki a jó mentéseket.

**Visszaállítás a legfrissebb mentésből:**

```sh
sh dev restore staging
```

1. A parancs a chartban lévő, felfüggesztett `restore` CronJobból indít Jobot.
2. A visszaállítás egyetlen tranzakció. Ha hibázik, minden marad, ahogy volt.
3. A séma is visszaáll, ezért az API újraindítás nélkül kész állapotba kerül.
4. Ellenőrzés: a parancs kiírja az importok és mérések számát, és megvárja a `/readyz` választ.

**Régebbi mentésből:**

```sh
sh dev k create job regi --from=cronjob/restore -n meroor-staging --dry-run=client -o yaml > .local/regi.yaml
# .local/regi.yaml: a BACKUP_FILE értéke legyen például /backup/meroor-20261213T124422Z.dump
sh dev k apply -f /work/.local/regi.yaml
```

A mentések listája a legutóbbi mentés naplójából és a `backup` kötetből látszik.

**Próba teljes kötetvesztéssel** (`sh dev drill restore`): a StatefulSet üres adatbázist indít, az API
helyesen nem jelenti magát késznek, majd a visszaállítás után minden mentés előtti adat megvan.

| | Cél | Mért |
|---|---|---|
| RPO (adatvesztés) | production: 30 perc, staging: 6 óra | a mentés utáni feltöltés elveszett, ahogy várható; a fájl újra feltölthető |
| RTO (helyreállás) | 15 perc | [drill-restore.txt](../evidence/drill-restore.txt); a parancsok azonnal követték egymást, az emberi reakcióidő nincs benne |

Ha nincs sikeres ütemezett mentés (`BackupTooOld`): `sh dev k get jobs -n <névtér>`, majd
`sh dev k logs job/<név> -n <névtér>`, végül kézi mentés.

## Riasztások

<a id="api-hibak"></a>
### API-hibák

1. Grafana: melyik állapotkód, mióta, és a *Futó verziók* táblában volt-e épp kiadás.
2. Ha a hiba kiadással kezdődött: `sh dev rollback <környezet>`, és csak utána elemzés.
3. Ha nem: *Figyelmeztetések és hibák* panel, majd `request_id` alapján a teljes kérés.
4. Nincs kész példány: `sh dev k describe pod -l app=api -n <névtér>`.

<a id="adatbazis"></a>
### Adatbázis

Az API ilyenkor 503-at ad `Retry-After` fejléccel, és nem indul újra feleslegesen. A worker vár, a
bérelt feladat nem vész el.

1. `sh dev k get pod db-0 -n <névtér>` és `sh dev k logs db-0 -n <névtér>`.
2. Ha a Pod hiányzik, az Argo CD és a StatefulSet visszahozza.
3. Ha az adat sérült vagy elveszett: visszaállítás mentésből.

<a id="elakadt-sor"></a>
### Elakadt sor

1. `sh dev k get pods -l app=worker -n <névtér>`: fut-e worker?
2. Ha nullára van állítva, a hiba a Gitben van: `git log -- deploy/envs`, majd revert.
3. Ha fut, a naplóban az `import attempt failed` sor mutatja az okot. Három sikertelenség után az
   import `meghiúsult` lesz, és a sor továbbmegy.
4. Az ok megszüntetése után a várakozó importok maguktól elkészülnek, a meghiúsultakat a felületen
   lehet újraindítani.

<a id="hianyzo-metrikak"></a>
### Hiányzó metrikák

Prometheus → *Status → Target health*. Ha a példány fut, de nem látszik, a NetworkPolicy vagy a
`metrics` nevű port hiányzik.

<a id="hozzaferes"></a>
## Hozzáférés és jelszócsere

```sh
sh dev k get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d
sh dev k get secret grafana-admin -n monitoring -o jsonpath='{.data.password}' | base64 -d
```

Jelszócsere: az `infra/variables.tf` fájlban a `secret_revision` növelése, majd `sh dev rotate`. A
parancs a Secret után az adatbázis-szerepkör jelszavát is átírja, újraindítja a példányokat, és
lefuttatja az e2e-próbát. A Secret cseréje önmagában (`tofu apply`) elszakítaná az alkalmazást az
adatbázistól.
