"""Kívülről látható felhasználói folyamatok egy már futó környezeten (BASE_URL).

Ugyanez fut a Compose-környezet, a staging és a production ellen. Egyedi mérőazonosítót
használ, ezért ismételhető, és nem zavarja a meglévő adatokat.
"""

import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx

BASE_URL = os.environ["BASE_URL"]
EXPECTED_VERSION = os.environ.get("EXPECTED_VERSION")
client = httpx.Client(base_url=BASE_URL, timeout=10)


def upload(content: str) -> str:
    response = client.post("/api/imports", files={"file": ("e2e.csv", content.encode())})
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


def wait_until_finished(import_id: str, seconds: int = 60) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        detail = client.get(f"/api/imports/{import_id}").raise_for_status().json()
        if detail["status"] not in ("queued", "processing"):
            return dict(detail)
        time.sleep(0.5)
    raise AssertionError(f"az import {seconds} mp alatt sem készült el")


def test_expected_version_is_running() -> None:
    running = client.get("/version").raise_for_status().json()["version"]
    assert EXPECTED_VERSION in (None, "", running)


def test_flow_1_upload_to_report() -> None:
    meter = f"E2E-{uuid.uuid4().hex[:8].upper()}"
    values = [100, 105, 110, 115, 145]
    rows = [f"{meter},2026-11-0{i + 1}T00:00:00+01:00,{v}" for i, v in enumerate(values)]
    detail = wait_until_finished(upload("\n".join(["meter_id,timestamp,value", *rows])))
    assert (detail["status"], detail["row_count"]) == ("completed", 5)
    report = client.get(f"/api/meters/{meter}/report").raise_for_status().json()
    assert [d["kwh"] for d in report["daily"]] == [5, 5, 5, 30]
    assert [(a["day"], a["kind"]) for a in report["anomalies"]] == [("2026-11-04", "spike")]


def test_flow_2_faulty_file_is_explained_then_corrected() -> None:
    meter = f"E2E-{uuid.uuid4().hex[:8].upper()}"
    bad = f"meter_id,timestamp,value\n{meter},2026-11-01T00:00:00,1\n{meter},x,2\n"
    detail = wait_until_finished(upload(bad))
    assert detail["status"] == "rejected"
    assert [(e["line"], e["code"]) for e in detail["errors"]] == [(2, "timezone"), (3, "timestamp")]
    assert client.get(f"/api/meters/{meter}/report").status_code == 404
    fixed = f"meter_id,timestamp,value\n{meter},2026-11-01T00:00:00+01:00,1\n"
    assert wait_until_finished(upload(fixed))["status"] == "completed"


def test_flow_3_repeated_upload_is_idempotent() -> None:
    meter = f"E2E-{uuid.uuid4().hex[:8].upper()}"
    content = f"meter_id,timestamp,value\n{meter},2026-11-01T00:00:00+01:00,1\n"
    import_id = upload(content)
    again = client.post("/api/imports", files={"file": ("masik-nev.csv", content.encode())})
    assert again.status_code == 200
    assert again.json() == {"id": import_id, "duplicate": True}


def test_upload_larger_than_the_in_memory_buffer() -> None:
    # 1 MB fölött a szerver ideiglenes fájlt ír: csak olvasható gyökérfájlrendszernél /tmp kell.
    meter = f"E2E-{uuid.uuid4().hex[:8].upper()}"
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [f"{meter},{(start + timedelta(minutes=i)).isoformat()},{i}" for i in range(25_000)]
    content = "\n".join(["meter_id,timestamp,value", *rows])
    assert len(content) > 1024 * 1024
    detail = wait_until_finished(upload(content))
    assert (detail["status"], detail["row_count"]) == ("completed", 25_000)
