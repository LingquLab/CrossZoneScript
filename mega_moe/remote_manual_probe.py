#!/usr/bin/env python3
"""核对本任务先前的无设备 Hydra 探针，并用独立进程组有界采集手动启动命令。"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

root = Path(sys.argv[1])
hosts = sys.argv[2:4]
command = ["/home/anaconda3/bin/mpiexec", "-launcher", "manual", "-hosts", ",".join(hosts),
           "-ppn", "1", "-n", "2", "/bin/true"]
expected = " ".join(command)
report = {"stage": "manual_cpu_probe", "device_workload_started": False, "previous_pids": []}
for path in Path("/proc").iterdir():
    if not path.name.isdigit():
        continue
    try:
        argv = (path / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        actual = [a.decode() for a in argv]
        if actual == command:
            report["previous_pids"].append(int(path.name))
    except (OSError, UnicodeError):
        pass
if len(report["previous_pids"]) > 1:
    print(json.dumps({**report, "status": "AMBIGUOUS_PREVIOUS_PROCESSES"}))
    raise SystemExit(2)
for pid in report["previous_pids"]:
    os.kill(pid, signal.SIGTERM)
    time.sleep(1)
    try:
        actual = (Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        if [a.decode() for a in actual] == command:
            os.kill(pid, signal.SIGKILL)
    except FileNotFoundError:
        pass
env = os.environ.copy()
env["HYDRA_LAUNCHER"] = "manual"
p = subprocess.Popen(["stdbuf", "-oL", "-eL", *command], stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, env=env, start_new_session=True)
try:
    output, _ = p.communicate(timeout=4)
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGTERM)
    try:
        output, _ = p.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        output, _ = p.communicate(timeout=3)
report.update(exit=p.returncode, output=output[:10000].decode("utf-8", "replace"), probe_terminated=p.poll() is not None)
(root / "manual-cpu-probe.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report))
