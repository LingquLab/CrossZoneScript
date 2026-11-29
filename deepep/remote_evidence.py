"""Read bounded task-owned build evidence without rerunning side effects."""
import json
import pathlib
import re

from remote_prepare import BASE


for name in ("build-shmem", "build-deepep-wheel"):
    status = BASE / (name + ".json")
    if status.exists():
        print(json.dumps(json.loads(status.read_text())), flush=True)
    for suffix in ("stdout", "stderr"):
        path = BASE / (name + "." + suffix)
        if not path.is_file():
            continue
        # Select diagnostics only. Never export bulk logs or source context.
        with path.open(errors="replace") as stream:
            errors = [line.strip()[:550] for line in stream if re.search(r"fatal error:|error:|^ERROR:|^fatal:|^RuntimeError:|^FileNotFoundError:|^AssertionError:|^CMake Error", line)]
        print(json.dumps({"log": path.name, "bytes": path.stat().st_size, "diagnostic_lines": errors[-8:]}), flush=True)
for name in ("wheel-result.json",):
    path = BASE / name
    if path.is_file():
        print(json.dumps(json.loads(path.read_text())), flush=True)
