import json
import logging

from meroor.logs import JsonFormatter


def test_log_entry_is_one_json_line_with_context() -> None:
    record = logging.makeLogRecord(
        {"msg": "több\nsor %s", "args": ("x",), "levelname": "INFO", "import_id": "42"}
    )
    line = JsonFormatter("worker").format(record)
    assert "\n" not in line
    entry = json.loads(line)
    assert entry["message"] == "több\nsor x"
    assert entry["component"] == "worker"
    assert entry["import_id"] == "42"
