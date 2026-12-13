# Döntések

Minden pont: mit választottam, mi volt az alternatíva, és mi az ára.

## PostgreSQL a feladatsor is

**Alternatíva:** Redis vagy RabbitMQ. A feltöltött fájl és a hozzá tartozó feladat így egy
tranzakcióban jön létre, nem fordulhat elő elmentett fájl feladat nélkül vagy fordítva. Eggyel
kevesebb állapotot tároló komponenst kell menteni, frissíteni és figyelni.
**Ára:** a worker másodpercenként lekérdez. A mért forgalom (kb. 37 kérés/mp) mellett ez elhanyagolható;
nagyságrendekkel nagyobb terhelésnél lenne érdemes váltani.

## Rögzített verziók, digest a telepítésben

Az alapképek, az eszközök és a kiadott image digesttel, a Python-csomagok hash-es `uv.lock`
fájllal rögzítettek. A chart el is utasítja a digest nélküli image-et. Egy tag később mást
jelenthet, a digest nem. **Ára:** a frissítés nem automatikus, ezt a Dependabot PR-jai kezelik.

## Alpine alapkép

Debian-alapú `slim` képpel indultam. Azonos kódnál a Trivy a `slim` image-ben 192 ismert
sérülékenységet talált (47 HIGH, mind javítás nélküli), az Alpine-osban egyet sem, és a méret 177
MB-ról 80 MB-ra csökkent ([összevetés](../evidence/alapkep-osszevetes.txt)). Minden csomagnak van
musl-os binárisa, a teljes tesztsor változtatás nélkül átment. **Ára:** musl libc, ezért a tesztek is
ugyanazon az alapképen futnak.

## Sérülékenységi kapu

A javítható HIGH és CRITICAL találat megállítja a kiadást. A javítás nélkülieket nem blokkoljuk,
mert nincs rájuk teendő, de a teljes lista a CI artifactjai közt megmarad. Kivételt a
`.trivyignore.yaml` fájlban, verziókövetve lehetne felvenni; jelenleg nincs.

<a id="titkok"></a>
## Titkok

Gitben nincs titok. Az adatbázis- és a Grafana-jelszót az OpenTofu `ephemeral` erőforrása
generálja, és write-only mezőn át írja a Kubernetes Secretbe, ezért a tervben és a state-ben sem
szerepel. A `sh dev drill isolation` ellenőrzi is, hogy a state nem tartalmazza.

**Alternatíva:** Sealed Secrets vagy SOPS. Ezekhez olyan visszafejtő kulcs kellene, amelyet minden
új klaszternek át kell adni, vagyis tiszta gépen egy titok átadása nélkül nem lehetne reprodukálni
a rendszert. Itt a jelszavaknak nincs külső jelentésük, ezért minden klaszter sajátot kap.

További rétegek: az Argo CD-projekt elutasítja a Gitből érkező Secretet, a gitleaks a teljes
történetet vizsgálja, a jelszó környezeti változóként (nem URL-ben) jut az alkalmazáshoz. Az
`.env.example` értéke csak a saját gépen futó fejlesztői adatbázishoz tartozik.
**Ára:** a Secret az etcd-ben alapértelmezés szerint csak base64-kódolt; éles fürtön titkosítani kellene.

<a id="iac"></a>
## OpenTofu és Argo CD határa

| Réteg | Eszköz | Mit kezel |
|---|---|---|
| gép | `tooling/kind.yaml` | klaszter, portok |
| alap | OpenTofu | névterek, kvóták, titkok, Argo CD, a gyökér-Application |
| tartalom | Argo CD | minden más |

Egy erőforrásnak egy gazdája van. Ha a Deploymentet az OpenTofu is kezelné, a két eszköz egymás
módosításait írná felül. Az OpenTofu azt hozza létre, aminek a GitOps előtt léteznie kell.

**Konfigurációkezelés Ansible nélkül.** Az Ansible tartósan élő, módosítható gépekhez való, ilyen itt
nincs. Az elvárt képességeket így teljesíti a rendszer:

| Képesség | Megoldás | Ellenőrzés |
|---|---|---|
| környezetenként eltérő, verziókövetett beállítás | `deploy/envs/*/values.yaml` | `sh dev check` rendereli mindkettőt |
| idempotens alkalmazás | szerveroldali apply; az OpenTofu ismételt futása nem változtat | `sh dev up` ismételve |
| a változás érvényre jut | a beállítás hash-e a Pod-sablonban, ezért új példány indul | chart |
| eltérés javítása | Argo CD self-heal | `sh dev drill drift` |
| hibás beállítás megállítása | séma-ellenőrzés, majd readiness | `sh dev drill badrelease` |

**State:** helyi fájl a `.local/` alatt, mert a klaszterrel együtt jön létre és törlődik. Csapatban
zárolható távoli backend kellene.

## Helm a telepítéshez

**Alternatíva:** Kustomize. A két környezet szerkezete azonos, csak néhány értékben tér el, és a
kiadásnak egyetlen kis fájlt (`release.yaml`) kell átírnia. Így a `git log` egy környezet kiadási
története, a `git revert` pedig a visszaállítás.

## Csak előre haladó migrációk

A migráció csak bővíthet (új tábla, új NULL-ozható oszlop, index), ezért az előző verzió az új sémán
is működik, és a verzió-visszaállításhoz nem kell sémát visszavonni. A bontást egy későbbi kiadás
végezheti. Minden kiadás a migráció előtt mentést készít. A lefuttatott migráció utólagos
módosítását hash-ellenőrzés tiltja.

## Saját, kis monitoring-chart

**Alternatíva:** kube-prometheus-stack. Az több tucat szabályt, operátort és CRD-t hozna, amelyeknek
itt nincs szerepe. Öt komponens elég, és mindegyik beállítása elfér néhány olvasható fájlban.
A naplógyűjtő a Kubernetes API-t használja, ezért nem kell neki hozzáférés a csomópont fájljaihoz.
**Ára:** a node-szintű metrikák hiányoznak, és egy Alloy-példány egyben szűk keresztmetszet.

## Automatikus szinkron productionön is

A production kapuja a Git-commit: az előléptetés (`sh dev promote`, GitHubon a kézzel indított
*Előléptetés productionre* workflow). Ha a szinkront is kézzel kellene indítani, a Git és a klaszter
hosszan eltérhetne. Az előléptetés elutasítja a nem egészséges staginget, és ugyanazt a digestet viszi
tovább, új image nem készül.
