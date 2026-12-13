"""Göngyölt mérőállásokból napi fogyasztás és anomáliák. Tiszta függvények, nincs I/O."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import pairwise
from statistics import median
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Europe/Budapest")
GAP_LIMIT = timedelta(hours=48)
SPIKE_FACTOR = 3
SPIKE_MIN_EXCESS = Decimal(1)
SPIKE_WINDOW_DAYS = 7
SPIKE_MIN_HISTORY = 3
MILLI = Decimal("0.001")


@dataclass(frozen=True)
class Anomaly:
    day: date
    kind: str
    detail: str


@dataclass
class MeterReport:
    daily: dict[date, Decimal] = field(default_factory=dict)
    anomalies: list[Anomaly] = field(default_factory=list)


def _next_midnight(moment: datetime) -> datetime:
    tomorrow = moment.astimezone(LOCAL_ZONE).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time.min, LOCAL_ZONE).astimezone(UTC)


def _split_by_day(start: datetime, end: datetime, used: Decimal) -> dict[date, Decimal]:
    """Az éjfélen átnyúló fogyasztást az eltelt idő arányában osztja szét.

    UTC-ben számol, ezért a 23 és 25 órás (óraátállításos) napok is helyes súlyt kapnak.
    """
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    total = Decimal((end - start).total_seconds())
    parts: dict[date, Decimal] = {}
    cursor = start
    while cursor < end:
        stop = min(_next_midnight(cursor), end)
        day = cursor.astimezone(LOCAL_ZONE).date()
        parts[day] = used * Decimal((stop - cursor).total_seconds()) / total
        cursor = stop
    return parts


def _find_spikes(daily: dict[date, Decimal]) -> list[Anomaly]:
    spikes = []
    days = sorted(daily)
    for index, day in enumerate(days):
        history = [daily[d] for d in days[max(0, index - SPIKE_WINDOW_DAYS) : index]]
        if len(history) < SPIKE_MIN_HISTORY:
            continue
        usual = median(history)
        if daily[day] > usual * SPIKE_FACTOR and daily[day] - usual > SPIKE_MIN_EXCESS:
            detail = f"{daily[day]} kWh, a megelőző napok mediánja {usual.quantize(MILLI)} kWh"
            spikes.append(Anomaly(day, "spike", detail))
    return spikes


def analyse_meter(readings: Sequence[tuple[datetime, Decimal]]) -> MeterReport:
    """Egy mérő összes, (időpont, állás) leolvasásából készít jelentést."""
    totals: defaultdict[date, Decimal] = defaultdict(Decimal)
    anomalies: list[Anomaly] = []
    for (start, before), (end, after) in pairwise(sorted(readings)):
        day = end.astimezone(LOCAL_ZONE).date()
        if after < before:
            # Mérőcsere vagy hibás leolvasás: ebből a szakaszból nem becslünk fogyasztást.
            anomalies.append(Anomaly(day, "counter_decrease", f"{before} → {after}"))
            continue
        if end - start > GAP_LIMIT:
            hours = int((end - start).total_seconds() // 3600)
            anomalies.append(Anomaly(day, "gap", f"{hours} óra leolvasás nélkül"))
        for part_day, used in _split_by_day(start, end, after - before).items():
            totals[part_day] += used
    daily = {day: totals[day].quantize(MILLI) for day in sorted(totals)}
    anomalies.extend(_find_spikes(daily))
    return MeterReport(daily, sorted(anomalies, key=lambda a: (a.day, a.kind)))
