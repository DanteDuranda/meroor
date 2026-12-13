from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from meroor.analysis import analyse_meter

BUDAPEST = ZoneInfo("Europe/Budapest")


def at(day: int, hour: int = 0, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=BUDAPEST)


def daily_series(usages: list[int]) -> list[tuple[datetime, Decimal]]:
    total, readings = Decimal(0), [(at(1), Decimal(0))]
    for index, used in enumerate(usages):
        total += used
        readings.append((at(1) + timedelta(days=index + 1), total))
    return readings


def test_consumption_over_midnight_is_split_by_elapsed_time() -> None:
    report = analyse_meter([(at(1, 18), Decimal(10)), (at(2, 6), Decimal(22))])
    assert report.daily == {
        date(2026, 11, 1): Decimal("6.000"),
        date(2026, 11, 2): Decimal("6.000"),
    }


def test_order_of_readings_does_not_matter() -> None:
    readings = daily_series([5, 6, 7])
    assert analyse_meter(readings[::-1]) == analyse_meter(readings)


def test_25_hour_day_gets_proportional_share() -> None:
    # 2026-10-25 a téli óraátállítás napja: 25 óra hosszú.
    start = datetime(2026, 10, 24, 22, tzinfo=UTC)  # 10-25 00:00 helyi idő
    report = analyse_meter([(start, Decimal(0)), (start + timedelta(hours=49), Decimal(49))])
    assert report.daily == {
        date(2026, 10, 25): Decimal("25.000"),
        date(2026, 10, 26): Decimal("24.000"),
    }


def test_decreasing_counter_is_flagged_and_not_counted() -> None:
    report = analyse_meter([(at(1), Decimal(100)), (at(1, 6), Decimal(5)), (at(1, 12), Decimal(8))])
    assert report.daily == {date(2026, 11, 1): Decimal("3.000")}
    assert [a.kind for a in report.anomalies] == ["counter_decrease"]


def test_gap_longer_than_48_hours_is_flagged() -> None:
    exactly = analyse_meter([(at(1), Decimal(0)), (at(3), Decimal(2))])
    longer = analyse_meter([(at(1), Decimal(0)), (at(3, 1), Decimal(2))])
    assert exactly.anomalies == []
    assert [a.kind for a in longer.anomalies] == ["gap"]


def test_spike_needs_history_and_three_times_the_median() -> None:
    assert analyse_meter(daily_series([5, 5, 100])).anomalies == []
    assert analyse_meter(daily_series([5, 5, 5, 15])).anomalies == []
    spike = analyse_meter(daily_series([5, 5, 5, 16])).anomalies
    assert [(a.day, a.kind) for a in spike] == [(date(2026, 11, 4), "spike")]


def test_single_reading_has_no_consumption() -> None:
    assert analyse_meter([(at(1), Decimal(1))]).daily == {}
