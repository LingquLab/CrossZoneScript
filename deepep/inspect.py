"""Read only compact stage statuses and selected terminal errors saved by this task."""
import json
import pathlib
import re

from common import LOGS, emit


if LOGS.exists():
    for path in sorted(LOGS.glob("*.json"))[-35:]:
        emit(json.loads(path.read_text(encoding="utf-8")))
    for path in sorted(LOGS.glob("*.stderr"))[-20:]:
        if not path.stat().st_size:
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        errors = [line[:600] for line in lines if re.match(r"^(AssertionError|RuntimeError|FileNotFoundError|subprocess\.[A-Za-z]+|ERROR:|fatal:|error:)", line)]
        if errors:
            emit({"saved_stderr": path.name, "errors": errors[-4:]})
    for path in sorted(LOGS.glob("prepare-host-*.stdout")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    emit({"saved_stdout": path.name, "report": item})
            except ValueError:
                pass
else:
    emit({"log_directory_exists": False, "working_directory": str(pathlib.Path.cwd())})
