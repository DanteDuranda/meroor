"""CSV-fájl értelmezése és soronkénti ellenőrzése. Tiszta függvények, nincs I/O.

Elfogadott formák:
    meter_id,timestamp,value     tizedespont
    meter_id;timestamp;value     tizedesvessző (magyar Excel-export)
"""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

HEADER = ["meter_id", "timestamp", "value"]
METER_ID = re.compile(r"[A-Z0-9][A-Z0-9-]{2,31}")
MAX_ROWS = 50_000
MAX_ERRORS = 200
MAX_VALUE = Decimal("99999999.999")


@dataclass(frozen=True, order=True)
class Reading:
    meter_id: str
    taken_at: datetime
    value: Decimal


@dataclass(frozen=True)
class RowError:
    line: int
    code: str
    message: str


@dataclass
class ParseResult:
    readings: list[Reading] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)


class _Invalid(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _parse_value(text: str, decimal_comma: bool) -> Decimal:
    if decimal_comma:
        text = text.replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise _Invalid("value", f"nem szám: {text[:40]!r}") from None
    if not value.is_finite() or not 0 <= value <= MAX_VALUE:
        raise _Invalid("value", f"0 és {MAX_VALUE} közötti érték kell: {text[:40]!r}")
    return value.quantize(Decimal("0.001"))


def _parse_timestamp(text: str, now: datetime) -> datetime:
    try:
        taken_at = datetime.fromisoformat(text)
    except ValueError:
        raise _Invalid("timestamp", f"nem ISO 8601 időpont: {text[:40]!r}") from None
    if taken_at.tzinfo is None:
        # Zóna nélkül az őszi óraátállításkor két különböző pillanatot is jelenthetne.
        raise _Invalid("timezone", f"hiányzó időzóna (pl. +01:00): {text[:40]!r}")
    if taken_at > now:
        raise _Invalid("future", f"jövőbeli időpont: {text[:40]!r}")
    return taken_at


def _parse_row(row: list[str], decimal_comma: bool, now: datetime) -> Reading:
    if len(row) != len(HEADER):
        raise _Invalid("columns", f"{len(HEADER)} oszlop kell, {len(row)} érkezett")
    meter_id, timestamp, value = (cell.strip() for cell in row)
    if not METER_ID.fullmatch(meter_id):
        raise _Invalid("meter_id", f"érvénytelen mérőazonosító: {meter_id[:40]!r}")
    return Reading(meter_id, _parse_timestamp(timestamp, now), _parse_value(value, decimal_comma))


def parse_readings(raw: bytes, now: datetime) -> ParseResult:
    """Minden hibás sort összegyűjt, hogy a felhasználó egy körben javíthassa a fájlt."""
    result = ParseResult()

    def fail(line: int, code: str, message: str) -> None:
        result.errors.append(RowError(line, code, message))

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        fail(0, "encoding", "a fájl nem UTF-8 kódolású")
        return result
    if "\x00" in text:
        fail(0, "encoding", "a fájl bináris adatot tartalmaz")
        return result

    semicolon = ";" in text.partition("\n")[0]
    rows = csv.reader(io.StringIO(text), delimiter=";" if semicolon else ",")
    seen: dict[tuple[str, datetime], int] = {}
    try:
        header = [cell.strip().lower() for cell in next(rows, [])]
        if header != HEADER:
            fail(1, "header", f"az első sornak ezt kell tartalmaznia: {','.join(HEADER)}")
            return result
        for row in rows:
            line = rows.line_num
            if not any(cell.strip() for cell in row):
                continue
            if len(result.errors) >= MAX_ERRORS:
                fail(line, "too_many_errors", f"{MAX_ERRORS} hiba után az ellenőrzés leállt")
                break
            if len(result.readings) >= MAX_ROWS:
                fail(line, "too_many_rows", f"legfeljebb {MAX_ROWS} mérés küldhető egy fájlban")
                break
            try:
                reading = _parse_row(row, semicolon, now)
            except _Invalid as error:
                fail(line, error.code, str(error))
                continue
            key = (reading.meter_id, reading.taken_at)
            if key in seen:
                fail(line, "duplicate", f"ugyanaz a mérő és időpont, mint a(z) {seen[key]}. sorban")
                continue
            seen[key] = line
            result.readings.append(reading)
    except csv.Error as error:
        fail(rows.line_num, "csv", f"hibás CSV-szerkezet: {error}")
    if not result.readings and not result.errors:
        fail(1, "empty", "a fájl nem tartalmaz mérést")
    return result
