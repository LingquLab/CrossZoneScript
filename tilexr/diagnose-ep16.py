"""Report bounded build-stage diagnostics from the saved EP16 attempt."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

from yundao_ep16 import inspect, load_nodes, ssh


parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
opts = parser.parse_args()
settings = json.loads(opts.args_file.read_text(encoding="utf-8"))
if not re.fullmatch(r"[a-z0-9-]{8,54}", settings["run_id"]):
    raise SystemExit("invalid run ID")
work = "/tmp/tilexr-ep16-" + settings["run_id"]
saved = Path("runs/yundao-ep16-build-node3/1/execution")
record = {}
for name in ("stdout", "stderr"):
    path = saved / (name + ".log")
    if path.is_file():
        with path.open("rb") as handle:
            record[name] = handle.read(12000).decode("utf-8", errors="replace")
try:
    prior = json.loads(record.get("stdout", ""))
except ValueError:
    prior = {}
statuses = {"build_node_not_idle", "built_one_node", "prepare_failed"}
builds = []
for build in prior.get("builds", [])[:1]:
    row = {key: build[key] for key in ("node", "exit") if type(build.get(key)) is int}
    if build.get("failed_stage") in {"source", "submodules", "cann", "configure", "build", "install", "host_contract"}:
        row["failed_stage"] = build["failed_stage"]
    builds.append(row)
details = {
    "prior_status": prior.get("status") if prior.get("status") in statuses else "unknown",
    "prior_builds": builds,
    "stderr_types": re.findall(r"^([A-Za-z]+(?:Error|Exception|Warning)):", record.get("stderr", ""), re.M),
}
nodes = load_nodes(Path(settings["inventory"]))
with ThreadPoolExecutor(max_workers=3) as pool:
    details["current_occupancy"] = [result for result, _ in pool.map(inspect, nodes)]

if builds:
    script = r'''python3 - "$1" <<'PY'
import json
from pathlib import Path
import re
import sys
run = Path(sys.argv[1])
logfile = run / "build.log"
checks = {
    "log_exists": logfile.is_file(),
    "source_exists": (run / "src/.git").is_dir(),
    "cmake_cache_exists": (run / "build/CMakeCache.txt").is_file(),
    "prepared_exists": (run / "prepared").is_file(),
    "binary_exists": (run / "install/bin/tilexr_combine_ht_test").is_file(),
}
patterns = {
    "dns": r"Could not resolve host|Temporary failure in name resolution",
    "connection": r"Failed to connect|Connection refused|connect timeout|Connection timed out|Unable to access",
    "proxy": r"proxy connect|Proxy Authentication|proxy returned|CONNECT tunnel",
    "transport": r"RPC failed|early EOF|unexpected disconnect|GnuTLS|HTTP/[0-9.]+ [45][0-9][0-9]",
    "certificate": r"certificate problem|SSL certificate|certificate verify failed",
    "no_commit": r"not our ref|couldn.t find remote ref|unadvertised object",
    "auth": r"could not read (username|password)|Authentication failed|403 Forbidden|repository not found",
    "not_found": r"No such file or directory|command not found|cannot find",
    "compile_error": r"fatal error:|error:|undefined reference|CMake Error",
    "disk": r"No space left on device",
    "kill": r"Killed|Terminated|out of memory",
    "dubious_ownership": r"dubious ownership",
}
if logfile.is_file():
    with logfile.open("rb") as source:
        source.seek(max(0, logfile.stat().st_size - 32768))
        log = source.read(32768).decode("utf-8", "replace")
    checks["log_bytes"] = logfile.stat().st_size
    checks["markers"] = [name for name, pattern in patterns.items() if re.search(pattern, log, re.I)]
    checks["missing_build_headers"] = sorted(set(re.findall(r"(?:fatal error:|cannot find)\s+['\x22]?([A-Za-z0-9_.-]+\.(?:h|hpp|so))\b", log)))[:6]
print(json.dumps(checks))
PY
'''
    code, output = ssh(nodes[2], script, 23, (work,))
    details["log_query_exit"] = code
    try:
        details["remote_build"] = json.loads(output)
    except ValueError:
        pass
print(json.dumps(details, sort_keys=True))
