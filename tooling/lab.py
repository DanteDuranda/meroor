"""A projekt egyetlen belépési pontja helyben és CI-ban. Az eszközkonténerben fut: sh dev <parancs>.

Ellenőrzések
  check                lint, típusok, titokkeresés, manifestek, riasztási szabályok, IaC, workflow-k
  test                 egységtesztek és integrációs tesztek valódi PostgreSQL-lel
  compose              Compose-környezet indítása és a felhasználói folyamatok próbája
  scan                 image építése, sérülékenységi kapu, SBOM

Kubernetes-labor
  up                   klaszter, OpenTofu, Argo CD, első kiadás stagingre és productionre
  release [verzió]     a HEAD commit kiadása stagingre
  promote              a stagingen ellenőrzött image előléptetése productionre
  rollback <környezet> az utolsó kiadás visszavonása (git revert)
  publish              a HEAD commit deploy/ könyvtárának közzététele a labor Git-szerverén
  status               állapot, futó image-ek, címek
  backup <környezet>   soron kívüli mentés
  restore <környezet>  visszaállítás a legfrissebb mentésből
  rotate               jelszócsere az infra/variables.tf secret_revision növelése után
  load <környezet>     mesterséges terhelés, majd a mért SLI-k
  drill <név|all>      próbák: crash, drift, badrelease, restore, isolation, alert
  k <...>              kubectl a labor klaszterén
  down                 a labor teljes törlése (klaszter, registry, Git-szerver, state)
"""

import base64
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import yaml

ROOT = Path("/work")
LOCAL = ROOT / ".local"
CLUSTER = "meroor"
NODE = f"{CLUSTER}-control-plane"
REGISTRY = "localhost:5005"
REPOSITORY = f"{REGISTRY}/meroor"
REGISTRY_IMAGE = (
    "registry:3@sha256:478f5cb50b0be69cec368703677c25cfc92f69b47dc35ad0d79f797f461f00d2"
)
STATE_REPO = Path("/srv/git/state.git")
STATE_URL = "git://meroor-git/state.git"
ENVIRONMENTS = {"staging": 30080, "production": 30081}
PROMETHEUS = f"http://{NODE}:30084"
DUMMY_IMAGE = ["--set", "image.repository=x,image.version=x,image.digest=sha256:" + "0" * 64]

evidence_file = None


# --- segédek ---------------------------------------------------------------------------------


class LabError(RuntimeError):
    pass


def log(message: str) -> None:
    line = f"[{datetime.now(UTC):%H:%M:%S}Z] {message}"
    print(line, flush=True)
    if evidence_file:
        evidence_file.write(line + "\n")
        evidence_file.flush()


def run(*command: str, check: bool = True, quiet: bool = False, **options) -> str:
    """Parancsot futtat. A kimenet a képernyőre és a bizonyítékfájlba is kerül."""
    merged = {"text": True, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT} | options
    with subprocess.Popen([str(c) for c in command], **merged) as process:
        lines = []
        for line in process.stdout:
            lines.append(line)
            if not quiet:
                print(line, end="", flush=True)
                if evidence_file:
                    evidence_file.write(line)
    output = "".join(lines)
    if check and process.returncode:
        if quiet:
            print(output[-4000:])
        raise LabError(f"sikertelen ({process.returncode}): {' '.join(map(str, command))[:300]}")
    return output.strip()


def out(*command: str, **options) -> str:
    return run(*command, quiet=True, stderr=subprocess.DEVNULL, **options)


def kubectl(*arguments: str, **options) -> str:
    return run("kubectl", *arguments, **options)


def get(kind: str, name: str = "", namespace: str = "", *extra: str) -> dict:
    command = ["kubectl", "get", kind, *([name] if name else []), "-o", "json", *extra]
    return json.loads(out(*command, *(["-n", namespace] if namespace else [])))


def wait(what: str, condition, seconds: int = 300, step: float = 2):
    """Addig próbálkozik, amíg a feltétel igaz nem lesz; visszaadja az értékét."""
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            if result := condition():
                return result
        except (LabError, OSError, http.client.HTTPException, KeyError, ValueError) as error:
            last = error
        time.sleep(step)
    raise LabError(
        f"időtúllépés ({seconds} mp): {what}" + (f"; utolsó hiba: {last}" if last else "")
    )


def http_json(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 10):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def base_url(env: str) -> str:
    return f"http://{NODE}:{ENVIRONMENTS[env]}"


def namespace(env: str) -> str:
    return f"meroor-{env}"


def upload(env: str, content: str, filename: str = "proba.csv") -> dict:
    boundary = uuid.uuid4().hex
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: text/csv\r\n\r\n{content}\r\n--{boundary}--\r\n"
    ).encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    return http_json(f"{base_url(env)}/api/imports", body, headers, timeout=30)


def import_state(env: str, import_id: str) -> dict:
    return http_json(f"{base_url(env)}/api/imports/{import_id}")


def finished(env: str, import_id: str, seconds: int = 120) -> dict:
    def done():
        state = import_state(env, import_id)
        return state if state["status"] not in ("queued", "processing") else None

    return wait(f"import lezárása: {import_id}", done, seconds, 0.5)


def small_csv(meter: str) -> str:
    return (
        "meter_id,timestamp,value\n"
        f"{meter},2026-11-01T00:00:00+01:00,100\n{meter},2026-11-02T00:00:00+01:00,110\n"
    )


def unique_meter(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


# --- ellenőrzések ----------------------------------------------------------------------------


def compose_test(*arguments: str) -> None:
    run("docker", "compose", "--progress", "quiet", "-f", "compose.test.yaml", *arguments, cwd=ROOT)


def check() -> None:
    log("Python: formázás, lint, típusok")
    compose_test("build", "tests")
    in_image = ["docker", "run", "--rm", "meroor:test"]
    run(*in_image, "ruff", "format", "--check", ".")
    run(*in_image, "ruff", "check", ".")
    run(*in_image, "mypy")

    log("Titokkeresés a teljes Git-történetben")
    run("gitleaks", "git", "--no-banner", "--redact", str(ROOT))

    log("Helm: renderelés, séma és biztonsági beállítások")
    with tempfile.TemporaryDirectory() as temp:
        charts = {
            env: ["deploy/chart", "-f", f"deploy/envs/{env}/values.yaml", *DUMMY_IMAGE]
            for env in ENVIRONMENTS
        }
        charts["monitoring"] = ["deploy/monitoring"]
        charts["argocd"] = ["deploy/argocd", "--set", "repoURL=git://example/state.git"]
        for name, arguments in charts.items():
            run("helm", "lint", "--quiet", *arguments, cwd=ROOT)
            target = Path(temp) / f"{name}.yaml"
            target.write_text(out("helm", "template", name, *arguments, cwd=ROOT) + "\n")
            # Az Argo CD saját típusaihoz nincs beépített séma.
            skip = ["-skip", "Application,AppProject"] if name == "argocd" else []
            run(
                "kubeconform", "-strict", "-summary", "-kubernetes-version", "1.36.0", *skip, target
            )
        run(
            "trivy",
            "config",
            "--quiet",
            "--severity",
            "HIGH,CRITICAL",
            "--exit-code",
            "1",
            "--ignorefile",
            ROOT / ".trivyignore.yaml",
            temp,
        )
    run(
        "trivy",
        "config",
        "--quiet",
        "--severity",
        "HIGH,CRITICAL",
        "--exit-code",
        "1",
        "--ignorefile",
        ".trivyignore.yaml",
        "Dockerfile",
        cwd=ROOT,
    )

    log("Prometheus-szabályok és tesztjeik")
    files = ROOT / "deploy/monitoring/files"
    run("promtool", "check", "config", "--syntax-only", "prometheus.yml", cwd=files)
    run("promtool", "test", "rules", "rules.test.yml", cwd=files)

    log("OpenTofu és GitHub Actions")
    with tempfile.TemporaryDirectory() as temp:
        environment = os.environ | {"TF_DATA_DIR": temp}
        run("tofu", "fmt", "-check", "-diff", cwd=ROOT / "infra")
        run(
            "tofu",
            "init",
            "-backend=false",
            "-input=false",
            "-lockfile=readonly",
            "-no-color",
            cwd=ROOT / "infra",
            env=environment,
            quiet=True,
        )
        run("tofu", "validate", "-no-color", cwd=ROOT / "infra", env=environment)
    run("actionlint", "-color=false", cwd=ROOT)
    log("CHECK OK")


def test() -> None:
    compose_test("build", "tests")
    try:
        compose_test("run", "--rm", "tests")
    finally:
        compose_test("down", "--volumes")
    log("TEST OK")


def e2e(network: str, url: str, version: str = "") -> None:
    run(
        "docker",
        "run",
        "--rm",
        "--network",
        network,
        "-e",
        f"BASE_URL={url}",
        "-e",
        f"EXPECTED_VERSION={version}",
        "meroor:test",
        "pytest",
        "-v",
        "--no-header",
        "-p",
        "no:cacheprovider",
        "tests/e2e",
    )


def compose() -> None:
    """Saját projektnévvel és porttal fut, hogy ne zavarja a fejlesztő nyitott környezetét."""
    command = ["docker", "compose", "--progress", "quiet", "-p", "meroor-e2e"]
    environment = os.environ | {"POSTGRES_PASSWORD": uuid.uuid4().hex, "API_PORT": "0"}
    compose_test("build", "tests")
    try:
        run(*command, "up", "--build", "--detach", "--wait", cwd=ROOT, env=environment)
        e2e("meroor-e2e_default", "http://api:8000")
    except LabError:
        run(*command, "logs", "--no-color", "--tail", "100", cwd=ROOT, env=environment, check=False)
        raise
    finally:
        run(*command, "down", "--volumes", cwd=ROOT, env=environment)
    log("COMPOSE OK")


def head_source(target: Path) -> str:
    """A HEAD commit tartalmát bontja ki: kiadás csak verziókövetett állapotból készülhet."""
    if out("git", "status", "--porcelain", cwd=ROOT):
        log("FIGYELEM: vannak nem commitolt módosítások, ezek kimaradnak a kiadásból")
    archive = subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, check=True, capture_output=True)
    with tarfile.open(fileobj=BytesIO(archive.stdout)) as tar:
        tar.extractall(target, filter="data")
    return out("git", "rev-parse", "HEAD", cwd=ROOT)


def build(version: str | None = None) -> str:
    """A HEAD commitból épít; visszaadja a verziót. Az image helyi neve: meroor:<verzió>."""
    with tempfile.TemporaryDirectory() as temp:
        commit = head_source(Path(temp))
        project = re.search(r'^version = "(.+)"', (Path(temp) / "pyproject.toml").read_text(), re.M)
        version = version or f"{project[1]}-{commit[:7]}"
        log(f"image építése: {version} (commit {commit[:7]})")
        run(
            "docker",
            "build",
            "--quiet",
            "--target",
            "runtime",
            "--build-arg",
            f"APP_VERSION={version}",
            "--build-arg",
            f"VCS_REF={commit}",
            "--tag",
            f"meroor:{version}",
            temp,
        )
    return version


def scan_image(image: str, name: str = "image") -> None:
    reports = LOCAL / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    log("SBOM (CycloneDX) és teljes sérülékenységi lista")
    run(
        "trivy",
        "image",
        "--quiet",
        "--format",
        "cyclonedx",
        "--output",
        reports / f"{name}.sbom.cdx.json",
        image,
    )
    run("trivy", "image", "--quiet", "--output", reports / f"{name}.vulnerabilities.txt", image)
    components = json.loads((reports / f"{name}.sbom.cdx.json").read_text())["components"]
    log(f"SBOM-komponensek száma: {len(components)}")
    log("Kapu: javítható HIGH/CRITICAL sérülékenység nem mehet tovább")
    run(
        "trivy",
        "image",
        "--quiet",
        "--severity",
        "HIGH,CRITICAL",
        "--ignore-unfixed",
        "--ignorefile",
        ROOT / ".trivyignore.yaml",
        "--exit-code",
        "1",
        image,
    )
    log("SCAN OK")


def scan() -> None:
    scan_image(f"meroor:{build()}")


# --- a kívánt állapot Git-repositoryja -------------------------------------------------------


class State:
    """A labor környezeteinek repositoryja: csak a deploy/ könyvtárat és a kiadásokat tartalmazza.

    A klaszterben futó Argo CD ezt figyeli. GitHubon ugyanezt a szerepet a main ág tölti be.
    """

    def __init__(self) -> None:
        self.path = Path(tempfile.mkdtemp())
        if not STATE_REPO.exists():
            run("git", "init", "--quiet", "--bare", "--initial-branch=main", STATE_REPO)
        run("git", "clone", "--quiet", STATE_REPO, self.path, quiet=True)
        self.git("config", "user.name", "meroor-release")
        self.git("config", "user.email", "release@meroor.invalid")

    def git(self, *arguments: str) -> str:
        return run("git", *arguments, cwd=self.path, quiet=True)

    def release_path(self, env: str) -> Path:
        return self.path / f"deploy/envs/{env}/release.yaml"

    def release(self, env: str) -> dict:
        return yaml.safe_load(self.release_path(env).read_text())["image"]

    def write_release(self, env: str, image: dict) -> None:
        path = self.release_path(env)
        comments = [line for line in path.read_text().splitlines() if line.startswith("#")]
        body = yaml.safe_dump({"image": image}, sort_keys=False)
        path.write_text("\n".join([*comments, body]))

    def sync_source(self) -> None:
        """Átveszi a HEAD deploy/ könyvtárát, de a labor saját kiadásait megtartja."""
        with tempfile.TemporaryDirectory() as temp:
            commit = head_source(Path(temp))
            kept = {
                env: self.release_path(env).read_text()
                for env in ENVIRONMENTS
                if self.release_path(env).exists()
            }
            shutil.rmtree(self.path / "deploy", ignore_errors=True)
            shutil.copytree(Path(temp) / "deploy", self.path / "deploy")
            for env, content in kept.items():
                self.release_path(env).write_text(content)
        self.commit(f"sync: deploy/ a(z) {commit[:7]} commitból")

    def commit(self, message: str) -> str:
        self.git("add", "--all")
        if self.git("status", "--porcelain"):
            self.git("commit", "--quiet", "--message", message)
            self.git("push", "--quiet", "origin", "HEAD:main")
            log(f"állapot-commit {self.git('rev-parse', '--short', 'HEAD')}: {message}")
        return self.git("rev-parse", "HEAD")


def argocd_refresh(*applications: str) -> None:
    for application in applications:
        kubectl(
            "annotate",
            "application",
            application,
            "-n",
            "argocd",
            "--overwrite",
            "argocd.argoproj.io/refresh=normal",
            quiet=True,
            check=False,
        )


def application_state(name: str) -> tuple[str, str, str]:
    status = get("application", name, "argocd").get("status", {})
    return (
        status.get("sync", {}).get("status", "?"),
        status.get("health", {}).get("status", "?"),
        status.get("sync", {}).get("revision", ""),
    )


def wait_application(name: str, revision: str, seconds: int = 420) -> None:
    def ready() -> bool:
        application = get("application", name, "argocd")
        operation = application["status"].get("operationState", {}).get("phase")
        return (
            application_state(name) == ("Synced", "Healthy", revision) and operation == "Succeeded"
        )

    argocd_refresh(name)
    wait(f"{name} Synced és Healthy a(z) {revision[:7]} commiton", ready, seconds)


def running_images(env: str) -> set[str]:
    pods = get("pods", "", namespace(env), "-l", "app in (api,worker)")["items"]
    return {
        container["image"]
        for pod in pods
        if "deletionTimestamp" not in pod["metadata"]
        for container in pod["spec"]["containers"]
    }


def wait_release(env: str, revision: str, image: dict) -> None:
    """Akkor kész, ha az Argo CD a várt committal egészséges, és csak a várt digest fut."""
    started = time.monotonic()
    wait_application(env, revision)
    expected = {f"{image['repository']}@{image['digest']}"}
    wait(
        f"{env}: minden példány a kiadott image-et futtatja",
        lambda: running_images(env) == expected,
    )
    log(f"{env}: fut a(z) {image['version']} ({time.monotonic() - started:.0f} mp)")
    e2e("kind", base_url(env), image["version"])


def deploy_image(local_image: str, version: str) -> tuple[State, str, dict]:
    remote = f"{REPOSITORY}:{version}"
    run("docker", "tag", local_image, remote)
    run("docker", "push", "--quiet", remote)
    digests = json.loads(
        out("docker", "image", "inspect", remote, "--format", "{{json .RepoDigests}}")
    )
    digest = next(d.split("@")[1] for d in digests if d.startswith(f"{REPOSITORY}@"))
    image = {"repository": REPOSITORY, "digest": digest, "version": version}
    state = State()
    state.sync_source()
    state.write_release("staging", image)
    return state, state.commit(f"release(staging): {version}"), image


def release(version: str | None = None) -> None:
    version = build(version)
    scan_image(f"meroor:{version}", f"release-{version}")
    _, revision, image = deploy_image(f"meroor:{version}", version)
    wait_release("staging", revision, image)
    log(f"RELEASE OK: staging = {version}")


def promote() -> None:
    state = State()
    image = state.release("staging")
    log(f"előléptetés: {image['version']} {image['digest'][:19]}; előbb staging ellenőrzése")
    if application_state("staging")[:2] != ("Synced", "Healthy"):
        raise LabError("a staging nem egészséges, az előléptetés elutasítva")
    if running_images("staging") != {f"{image['repository']}@{image['digest']}"}:
        raise LabError("a stagingen nem az előléptetendő image fut, az előléptetés elutasítva")
    e2e("kind", base_url("staging"), image["version"])
    state.write_release("production", image)
    revision = state.commit(f"promote(production): {image['version']}")
    wait_release("production", revision, image)
    log(f"PROMOTE OK: production = {image['version']}")


def rollback(env: str) -> None:
    state = State()
    path = f"deploy/envs/{env}/release.yaml"
    last = state.git("log", "-1", "--format=%H", "--", path)
    before = state.git("show", f"{last}^:{path}")
    if not yaml.safe_load(before)["image"]["digest"]:
        raise LabError("az első kiadásnak nincs előzménye, nincs mire visszaállni")
    log(f"visszavonás: {state.git('log', '-1', '--format=%h %s', last)}")
    state.git("revert", "--no-edit", last)
    state.git("push", "--quiet", "origin", "HEAD:main")
    image = state.release(env)
    wait_release(env, state.git("rev-parse", "HEAD"), image)
    log(f"ROLLBACK OK: {env} = {image['version']}")


def publish() -> None:
    state = State()
    state.sync_source()
    revision = state.git("rev-parse", "HEAD")
    for name in ("root", *ENVIRONMENTS, "monitoring"):
        wait_application(name, revision)
        log(f"{name}: szinkronban")


# --- klaszter --------------------------------------------------------------------------------


def container_running(name: str) -> bool:
    return out("docker", "inspect", "-f", "{{.State.Running}}", name, check=False) == "true"


def cluster_exists() -> bool:
    return CLUSTER in out("kind", "get", "clusters", check=False).split()


def connect() -> None:
    """Az eszközkonténert a klaszter hálózatára köti, így nem kell host networking."""
    if cluster_exists():
        run("docker", "network", "connect", "kind", os.uname().nodename, check=False, quiet=True)


def start_service(name: str, *arguments: str) -> None:
    if not container_running(name):
        run("docker", "rm", "-f", name, check=False, quiet=True)
        run(
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "kind",
            "--restart=unless-stopped",
            *arguments,
            quiet=True,
        )
        log(f"elindítva: {name}")


def tofu(*arguments: str) -> None:
    environment = os.environ | {
        "TF_DATA_DIR": "/tmp/tofu",
        "TF_VAR_kubeconfig": os.environ["KUBECONFIG"],
        "TF_VAR_gitops_repo_url": os.environ.get("GITOPS_REPO_URL", STATE_URL),
    }
    (LOCAL / "tofu").mkdir(parents=True, exist_ok=True)
    run(
        "tofu",
        "init",
        "-input=false",
        "-lockfile=readonly",
        "-no-color",
        cwd=ROOT / "infra",
        env=environment,
        quiet=True,
    )
    run("tofu", *arguments, "-no-color", cwd=ROOT / "infra", env=environment)


def up() -> None:
    LOCAL.mkdir(exist_ok=True)
    if not cluster_exists():
        log("kind-klaszter létrehozása")
        run(
            "kind",
            "create",
            "cluster",
            "--name",
            CLUSTER,
            "--config",
            ROOT / "tooling/kind.yaml",
            "--kubeconfig",
            "/tmp/kubeconfig",
            "--wait",
            "180s",
        )
    kubeconfig = Path(os.environ["KUBECONFIG"])
    kubeconfig.write_text(out("kind", "get", "kubeconfig", "--internal", "--name", CLUSTER) + "\n")
    kubeconfig.chmod(0o600)
    connect()

    start_service(
        "meroor-registry",
        "-p",
        "127.0.0.1:5005:5000",
        "-v",
        "meroor-registry:/var/lib/registry",
        REGISTRY_IMAGE,
    )
    run(
        "docker",
        "build",
        "--quiet",
        "-t",
        "meroor-git",
        "-f",
        ROOT / "tooling/git.Dockerfile",
        ROOT / "tooling",
        quiet=True,
    )
    start_service("meroor-git", "-v", "meroor-git:/srv/git:ro", "meroor-git")
    certs = f"/etc/containerd/certs.d/{REGISTRY}"
    run(
        "docker",
        "exec",
        NODE,
        "sh",
        "-c",
        f"mkdir -p {certs} && echo '[host.\"http://meroor-registry:5000\"]' > {certs}/hosts.toml",
    )

    version = build()
    scan_image(f"meroor:{version}", f"release-{version}")
    _, _, image = deploy_image(f"meroor:{version}", version)
    state = State()
    if not state.release("production")["digest"]:
        # Az első telepítéskor még nincs mit léptetni: mindkét környezet ugyanazt kapja.
        state.write_release("production", image)
        state.commit(f"release(production): első telepítés, {version}")
    revision = state.git("rev-parse", "HEAD")

    log("OpenTofu: névterek, kvóták, titkok, Argo CD")
    tofu("apply", "-auto-approve", "-input=false")
    compose_test("build", "tests")
    for name in ("root", "monitoring"):
        wait(f"{name} Application", lambda n=name: get("application", n, "argocd"), 180)
        wait_application(name, revision, 600)
        log(f"{name}: szinkronban")
    for env in ENVIRONMENTS:
        wait_release(env, revision, state.release(env))
    status()
    log("UP OK")


def down() -> None:
    run("kind", "delete", "cluster", "--name", CLUSTER, check=False)
    run("docker", "rm", "-f", "meroor-registry", "meroor-git", check=False, quiet=True)
    run("docker", "volume", "rm", "meroor-registry", check=False, quiet=True)
    # A Git-kötetet ez a konténer is használja, ezért nem törölhető, csak kiüríthető.
    shutil.rmtree(STATE_REPO, ignore_errors=True)
    shutil.rmtree(LOCAL / "tofu", ignore_errors=True)
    Path(os.environ["KUBECONFIG"]).unlink(missing_ok=True)
    log("DOWN OK")


def status() -> None:
    kubectl("get", "applications", "-n", "argocd")
    for env in ENVIRONMENTS:
        version = http_json(f"{base_url(env)}/version")
        log(f"{env}: {version['version']}, séma {version['schema']}")
        for image in running_images(env):
            log(f"  {image}")
    log("Staging http://127.0.0.1:8180  Production http://127.0.0.1:8181")
    log(
        "Grafana http://127.0.0.1:8182  Argo CD http://127.0.0.1:8183  Prometheus http://127.0.0.1:8184"
    )


# --- mentés, visszaállítás, terhelés ---------------------------------------------------------


def run_job(env: str, cronjob: str) -> str:
    name = f"{cronjob}-kezi-{int(time.time())}"
    ns = namespace(env)
    kubectl("create", "job", name, f"--from=cronjob/{cronjob}", "-n", ns, quiet=True)

    def ended():
        conditions = get("job", name, ns)["status"].get("conditions", [])
        return next((c["type"] for c in conditions if c["type"] in ("Complete", "Failed")), None)

    result = wait(f"{name} lefutása", ended, 600, 1)
    logs = kubectl("logs", f"job/{name}", "-n", ns, quiet=True)
    for line in logs.splitlines():
        log(f"  {cronjob}: {line}")
    if result != "Complete":
        raise LabError(f"{name} sikertelen")
    return logs


def backup(env: str) -> None:
    run_job(env, "backup")
    log("BACKUP OK")


def restore(env: str) -> None:
    run_job(env, "restore")
    wait("API kész", lambda: http_json(f"{base_url(env)}/readyz")["status"] == "ready", 120)
    log("RESTORE OK")


def rotate() -> None:
    """Új jelszavakat állít be. A Secret cseréje önmagában elszakítaná az alkalmazást a régi
    jelszavú adatbázistól, ezért a szerepkör jelszavát és a példányokat is frissíteni kell."""
    tofu("apply", "-auto-approve", "-input=false")
    for env in ENVIRONMENTS:
        ns = namespace(env)
        encoded = get("secret", "database", ns)["data"]["password"]
        # Szabványos bemeneten megy, hogy a jelszó ne látsszon a folyamatlistában vagy naplóban.
        sql = f"ALTER ROLE meroor PASSWORD '{base64.b64decode(encoded).decode()}';"
        kubectl(
            "exec",
            "-i",
            "db-0",
            "-n",
            ns,
            "--",
            "psql",
            "-q",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "meroor",
            stdin=_pipe(sql),
        )
        for name in ("api", "worker"):
            kubectl("rollout", "restart", f"deployment/{name}", "-n", ns)
        for name in ("api", "worker"):
            kubectl("rollout", "status", f"deployment/{name}", "-n", ns, "--timeout=180s")
        e2e("kind", base_url(env))
    kubectl("rollout", "restart", "deployment/grafana", "-n", "monitoring")
    log("ROTATE OK")


def query(expression: str) -> dict[str, float]:
    url = f"{PROMETHEUS}/api/v1/query?" + urllib.parse.urlencode({"query": expression})
    result = http_json(url)["data"]["result"]
    return {r["metric"].get("namespace", ""): float(r["value"][1]) for r in result}


class Traffic:
    """Folyamatos olvasó és író forgalom a háttérben; összesíti a válaszokat."""

    def __init__(self, env: str, interval: float = 0.1) -> None:
        self.env, self.interval = env, interval
        self.codes: dict[str, int] = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _count(self, action) -> None:
        try:
            action()
            code = "2xx"
        except urllib.error.HTTPError as error:
            code = f"{error.code // 100}xx"
        except (OSError, http.client.HTTPException) as error:
            code = type(error).__name__
        self.codes[code] = self.codes.get(code, 0) + 1

    def _loop(self) -> None:
        number = 0
        while not self.stop.wait(self.interval):
            number += 1
            if number % 10 == 0:
                self._count(lambda: upload(self.env, small_csv(unique_meter("LOAD"))))
            else:
                self._count(lambda: http_json(f"{base_url(self.env)}/api/imports"))

    def __enter__(self) -> Traffic:
        self.thread.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop.set()
        self.thread.join(20)

    def failures(self) -> int:
        return sum(count for code, count in self.codes.items() if code != "2xx")


def load(env: str, seconds: str = "120") -> None:
    log(f"terhelés: {env}, {seconds} mp, 4 szál")
    workers = [Traffic(env, 0.05) for _ in range(4)]
    for worker in workers:
        worker.__enter__()
    time.sleep(int(seconds))
    for worker in workers:
        worker.__exit__()
    totals: dict[str, int] = {}
    for worker in workers:
        for code, count in worker.codes.items():
            totals[code] = totals.get(code, 0) + count
    log(f"kliensoldali válaszok: {totals}")
    time.sleep(20)
    for name, expression in {
        "kérés/mp (5 perc)": "meroor:http_requests:rate5m",
        "hibaarány (5 perc), cél < 0,005": "meroor:http_error_ratio:rate5m",
        "300 ms alatti arány (5 perc), cél >= 0,95": "meroor:http_fast_ratio:rate5m",
        "p95 válaszidő mp (5 perc)": "meroor:http_latency_seconds:p95_5m",
        "30 mp-en belül kész importok (1 óra), cél >= 0,99": "meroor:import_good_ratio:rate1h",
    }.items():
        log(f"{name}: {query(expression).get(namespace(env))}")
    log("LOAD OK")


# --- helyreállítási próbák -------------------------------------------------------------------


def require(condition: bool, message: str) -> None:
    log(("PASS  " if condition else "FAIL  ") + message)
    if not condition:
        raise LabError(message)


def drill_crash() -> None:
    """A workert feldolgozás közben SIGKILL éri; a bérlet lejárta után a munka folytatódik."""
    env, ns = "staging", namespace("staging")
    prefix = f"CR{uuid.uuid4().hex[:6].upper()}"
    content = out("python3", ROOT / "samples/generate.py", "--rows", "50000", "--prefix", prefix)
    import_id = upload(env, content + "\n")["id"]
    wait(
        "feldolgozás alatt",
        lambda: import_state(env, import_id)["status"] == "processing",
        30,
        0.05,
    )
    container = out(
        "docker",
        "exec",
        NODE,
        "crictl",
        "ps",
        "-q",
        "--name",
        "^worker$",
        "--label",
        f"io.kubernetes.pod.namespace={ns}",
    ).split()[0]
    run("docker", "exec", NODE, "crictl", "stop", "--timeout", "0", container, quiet=True)
    killed = time.monotonic()
    state = import_state(env, import_id)
    log(f"worker SIGKILL; import állapota: {state['status']}, próbálkozás: {state['attempts']}")
    require(state["status"] == "processing", "a worker valóban feldolgozás közben halt meg")
    meters = http_json(f"{base_url(env)}/api/meters")
    require(
        not any(m["meter_id"].startswith(prefix) for m in meters), "nincs részlegesen mentett adat"
    )
    state = finished(env, import_id, 180)
    log(f"lezárva {time.monotonic() - killed:.0f} mp-cel a leállás után: {state['status']}")
    require(state["status"] == "completed" and state["attempts"] == 2, "a 2. próbálkozás befejezte")
    meters = http_json(f"{base_url(env)}/api/meters")
    total = sum(m["readings"] for m in meters if m["meter_id"].startswith(prefix))
    require(total == 50_000, f"minden mérés pontosan egyszer szerepel ({total})")


def drill_drift() -> None:
    """Kézi beavatkozás a klaszterben: az Argo CD visszaállítja a Gitben rögzített állapotot."""
    ns = namespace("production")
    desired = get("deployment", "api", ns)["spec"]["replicas"]
    kubectl("scale", "deployment/api", "--replicas=1", "-n", ns)
    started = time.monotonic()
    wait(
        "példányszám helyreáll",
        lambda: get("deployment", "api", ns)["spec"]["replicas"] == desired,
        120,
        0.5,
    )
    log(f"példányszám ismét {desired} ({time.monotonic() - started:.1f} mp)")
    old = get("service", "api", ns)["metadata"]["uid"]
    kubectl("delete", "service", "api", "-n", ns)
    started = time.monotonic()
    # A uid nélkül a még le nem bontott régi útvonal válasza hamis sikert mutatna.
    wait(
        "új Service jön létre",
        lambda: get("service", "api", ns)["metadata"]["uid"] != old,
        120,
        0.2,
    )
    wait(
        "az új Service válaszol",
        lambda: http_json(f"{base_url('production')}/readyz", timeout=2)["status"] == "ready",
        120,
        0.2,
    )
    log(f"a törölt Service visszaállt ({time.monotonic() - started:.1f} mp)")
    require(True, "mindkét eltérés emberi beavatkozás nélkül megszűnt")


def drill_badrelease() -> None:
    """Induláskor összeomló verzió kerül ki: a forgalmat a régi szolgálja ki, majd git revert."""
    env, ns = "staging", namespace("staging")
    good = State().release(env)
    broken = f"{good['version']}-hibas"
    dockerfile = (
        f"FROM {good['repository']}@{good['digest']}\nUSER 0\n"
        "RUN f=$(python -c 'import meroor.api as m; print(m.__file__)') && "
        "echo 'raise SystemExit(\"szandekosan hibas kiadas\")' > $f\nUSER 10001:10001\n"
    )
    run("docker", "build", "--quiet", "-t", f"meroor:{broken}", "-", stdin=_pipe(dockerfile))
    with Traffic(env) as traffic:
        deploy_image(f"meroor:{broken}", broken)
        argocd_refresh(env)

        def crashing():
            pods = get("pods", "", ns, "-l", "app=api")["items"]
            return any(
                s.get("restartCount", 0) >= 2
                for p in pods
                for s in p["status"].get("containerStatuses", [])
            )

        wait("az új API-példány összeomlik", crashing, 240)
        log(f"a hibás kiadás állapota: {application_state(env)[:2]}")
        kubectl("get", "pods", "-n", ns, "-l", "app=api")
        version = http_json(f"{base_url(env)}/version")["version"]
        require(
            version == good["version"], f"a felhasználókat továbbra is a(z) {version} szolgálja ki"
        )
        refused = False
        try:
            promote()
        except LabError as error:
            refused = True
            log(f"előléptetési kísérlet: {error}")
        require(refused, "a hibás verzió nem léptethető elő productionre")
        started = time.monotonic()
        rollback(env)
        log(f"visszaállás a reverttől a sikeres e2e-próbáig: {time.monotonic() - started:.0f} mp")
    log(f"kliensoldali válaszok a teljes próba alatt: {traffic.codes}")
    require(traffic.failures() == 0, "a hibás kiadás és a visszaállás alatt nem volt hibás válasz")


def _pipe(text: str):
    file = tempfile.TemporaryFile()  # noqa: SIM115 - a folyamat lezárásáig nyitva kell maradnia
    file.write(text.encode())
    file.seek(0)
    return file


def drill_restore() -> None:
    """Teljes adatbáziskötet-vesztés, majd visszaállítás a mentésből; RPO és RTO mérése."""
    env, ns = "staging", namespace("staging")
    before, after = unique_meter("MENTETT"), unique_meter("ELVESZO")
    require(
        finished(env, upload(env, small_csv(before))["id"])["status"] == "completed",
        f"mentés előtti adat: {before}",
    )
    backup(env)
    require(
        finished(env, upload(env, small_csv(after))["id"])["status"] == "completed",
        f"mentés utáni adat: {after}",
    )

    volume = get("pvc", "data-db-0", ns)["spec"]["volumeName"]
    kubectl("delete", "pvc", "data-db-0", "-n", ns, "--wait=false")
    kubectl("delete", "pod", "db-0", "-n", ns, "--grace-period=0", "--force", quiet=True)
    started = time.monotonic()

    def new_database() -> bool:
        claim = get("pvc", "data-db-0", ns)
        if claim["spec"].get("volumeName") in (None, volume) or claim["status"]["phase"] != "Bound":
            return False
        pod = get("pod", "db-0", ns)
        return any(
            c["type"] == "Ready" and c["status"] == "True" for c in pod["status"]["conditions"]
        )

    wait("új, üres adatbázis", new_database, 240, 1)
    log(f"a kötet elveszett, üres adatbázis indult ({time.monotonic() - started:.0f} mp)")
    pod = get("pods", "", ns, "-l", "app=api")["items"][0]["metadata"]["name"]
    answer = kubectl(
        "exec",
        pod,
        "-n",
        ns,
        "--",
        "python",
        "-c",
        (
            "import urllib.request as u, urllib.error as e\n"
            "try: r = u.urlopen('http://127.0.0.1:8000/readyz')\n"
            "except e.HTTPError as x: r = x\n"
            "print(r.status, r.read().decode())"
        ),
        quiet=True,
    )
    require(answer.startswith("503"), f"séma nélküli adatbázissal az API nem kész ({answer})")
    restore(env)
    log(f"RTO (kötetvesztéstől a kész API-ig): {time.monotonic() - started:.0f} mp")

    meters = {m["meter_id"] for m in http_json(f"{base_url(env)}/api/meters")}
    require(before in meters, "a mentés előtti adat visszaállt")
    require(after not in meters, "a mentés utáni adat elveszett: az RPO a mentési időköz")
    require(
        finished(env, upload(env, small_csv(after))["id"])["status"] == "completed",
        "az elveszett fájl újra feltölthető, a feldolgozás működik",
    )


def drill_isolation() -> None:
    """A környezetek elkülönítése a hálózaton és a jogosultságokban."""
    probe = (
        "import socket,sys\n"
        "try: socket.create_connection((sys.argv[1], int(sys.argv[2])), 4); print('nyitott')\n"
        "except OSError as e: print('zart', type(e).__name__)"
    )

    def reach(host: str, port: str) -> str:
        result = kubectl(
            "exec",
            "deploy/worker",
            "-n",
            namespace("staging"),
            "--",
            "python",
            "-c",
            probe,
            host,
            port,
            quiet=True,
        )
        log(f"  {host}:{port} → {result}")
        return result

    # Csak az időtúllépés bizonyít tiltást: a névfeloldási hiba (gaierror) is OSError lenne.
    blocked = "zart TimeoutError"

    require(reach("db", "5432") == "nyitott", "staging worker → staging adatbázis: elérhető")
    other = f"db-0.db.{namespace('production')}.svc.cluster.local"
    require(reach(other, "5432") == blocked, "staging worker → production adatbázis: tiltva")
    require(reach("1.1.1.1", "443") == blocked, "staging worker → internet: tiltva")
    passwords = {
        get("secret", "database", namespace(env))["data"]["password"] for env in ENVIRONMENTS
    }
    require(len(passwords) == 2, "a két környezet adatbázisjelszava különbözik")
    identity = kubectl("exec", "deploy/api", "-n", namespace("production"), "--", "id", quiet=True)
    require(
        "uid=10001" in identity and "gid=10001" in identity, f"az API nem rootként fut ({identity})"
    )
    denied = kubectl(
        "run",
        "privileged",
        "-n",
        namespace("staging"),
        "--image=x",
        "--privileged",
        "--restart=Never",
        check=False,
        quiet=True,
    )
    require("violates PodSecurity" in denied, "emelt jogú Podot a névtér elutasít")
    state_file = LOCAL / "tofu/terraform.tfstate"
    if state_file.exists():
        text = state_file.read_text()
        leaked = any(base64.b64decode(p).decode() in text or p in text for p in passwords)
        require(not leaked, "a jelszavak nem szerepelnek az OpenTofu state-ben")


def drill_alert() -> None:
    """Hibás konfiguráció leállítja a workert: a riasztás jelez, a javítás után megszűnik."""
    env, ns = "staging", namespace("staging")

    def firing() -> bool:
        return ns in query('ALERTS{alertname="ImportQueueStalled",alertstate="firing"}')

    require(not firing(), "kiindulás: nincs aktív ImportQueueStalled riasztás")
    state = State()
    values = state.path / f"deploy/envs/{env}/values.yaml"
    values.write_text(values.read_text() + "\nworker:\n  replicas: 0\n")
    revision = state.commit("config(staging): worker leállítása (szándékos hiba)")
    wait_application(env, revision)
    wait("nincs futó worker", lambda: not get("pods", "", ns, "-l", "app=worker")["items"], 90)
    import_id = upload(env, small_csv(unique_meter("ALERT")))["id"]
    started = time.monotonic()
    require(
        http_json(f"{base_url(env)}/readyz")["status"] == "ready",
        "az API közben késznek látszik: a healthcheck ezt a hibát nem mutatja",
    )
    wait("a riasztás megszólal", firing, 240, 2)
    log(f"ImportQueueStalled aktív {time.monotonic() - started:.0f} mp-cel a feltöltés után")
    state.git("revert", "--no-edit", "HEAD")
    state.git("push", "--quiet", "origin", "HEAD:main")
    log("javítás: git revert")
    wait_application(env, state.git("rev-parse", "HEAD"))
    result = finished(env, import_id)
    require(result["status"] == "completed", "a várakozó import a javítás után elkészült")
    wait("a riasztás megszűnik", lambda: not firing(), 120, 2)
    require(True, "a riasztás megszűnt")


DRILLS = {
    "isolation": drill_isolation,
    "crash": drill_crash,
    "drift": drill_drift,
    "badrelease": drill_badrelease,
    "restore": drill_restore,
    "alert": drill_alert,
}


def drill(name: str) -> None:
    global evidence_file
    for selected in DRILLS if name == "all" else [name]:
        with recording(f"drill-{selected}"):
            log(f"=== {selected}: {DRILLS[selected].__doc__}")
            DRILLS[selected]()
            log(f"DRILL OK: {selected}")


# --- belépési pont ---------------------------------------------------------------------------


class recording:
    """A parancs teljes kimenetét a .local/evidence/ könyvtárba is menti."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self) -> None:
        global evidence_file
        folder = LOCAL / "evidence"
        folder.mkdir(parents=True, exist_ok=True)
        self.previous = evidence_file
        evidence_file = (folder / f"{self.name}.txt").open("w", encoding="utf-8")
        commit = out("git", "rev-parse", "--short", "HEAD", cwd=ROOT, check=False)
        evidence_file.write(f"# sh dev {' '.join(sys.argv[1:])}\n")
        evidence_file.write(f"# {datetime.now(UTC):%Y-%m-%d %H:%M} UTC, commit {commit}\n\n")

    def __exit__(self, *_) -> None:
        global evidence_file
        evidence_file.close()
        evidence_file = self.previous


COMMANDS = {
    f.__name__: f
    for f in (
        check,
        test,
        compose,
        scan,
        up,
        down,
        release,
        promote,
        rollback,
        publish,
        status,
        backup,
        restore,
        rotate,
        load,
        drill,
    )
}
CLUSTER_FREE = {"check", "test", "compose", "scan", "up", "down"}


def main() -> int:
    name, *arguments = sys.argv[1:] or ["help"]
    if name == "k":
        connect()
        return subprocess.call(["kubectl", *arguments])
    if name not in COMMANDS:
        print(__doc__)
        return 0 if name in ("help", "--help") else 2
    if name not in CLUSTER_FREE:
        if not cluster_exists():
            print("Nincs futó labor. Indítás: sh dev up", file=sys.stderr)
            return 2
        connect()
    if name in ("rollback", "backup", "restore", "load") and arguments[:1] not in (
        ["staging"],
        ["production"],
    ):
        print(f"Használat: sh dev {name} staging|production", file=sys.stderr)
        return 2
    if name == "drill" and (not arguments or arguments[0] not in [*DRILLS, "all"]):
        print(f"Használat: sh dev drill {'|'.join([*DRILLS, 'all'])}", file=sys.stderr)
        return 2
    try:
        with recording(name):
            COMMANDS[name](*arguments)
    except LabError as error:
        print(f"\nHIBA: {error}", file=sys.stderr)
        return 1
    finally:
        # Linuxon a root tulajdonú kimenet ne zavarja a felhasználót.
        if owner := os.environ.get("HOST_OWNER"):
            subprocess.run(["chown", "-R", owner, LOCAL], check=False, stderr=subprocess.DEVNULL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
