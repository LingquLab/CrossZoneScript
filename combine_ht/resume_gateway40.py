"""Resume complete Gateway 40-core checkpoints once public_fp8 accepts SSH."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
import time

from gateway40 import CAMPAIGN, CHUNKS, REMOTE, REVISION, ROOT, WORKER, fetch_source
from run import SSH, StageFailure, checked

RECONCILE = r"""
import json
from pathlib import Path
import sys

base = Path(sys.argv[1])
active = []
for process in Path("/proc").iterdir():
    if not process.name.isdecimal():
        continue
    try:
        args = (process / "cmdline").read_bytes().decode(errors="replace").split("\0")
    except OSError:
        continue
    if any(arg.startswith(str(base) + "/") and arg.endswith(("/worker.py", "/bench_gateway_reduce.py"))
           for arg in args):
        active.append(int(process.name))
print(json.dumps({"campaign_present": base.is_dir(), "active": active}))
"""

RESUME = r"""
import csv
import importlib.util
import json
import math
from types import SimpleNamespace

output = run / "resume" / mode
output.mkdir(parents=True, exist_ok=True)
spec = importlib.util.spec_from_file_location("bench_gateway_resume", launcher / "bench_send.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
keys = ("chunk", "cores", "server", "rank", "round", "iteration")
expected = {(chunk, server) for chunk in bench.CHUNKS for server in range(8)}
checkpoints = {}
for previous in (run / mode / "rank-times.csv", output / "rank-times.csv"):
    if not previous.is_file():
        continue
    groups = {}
    with previous.open() as stream:
        for row in csv.DictReader(stream):
            try:
                fields = {key: int(row[key]) for key in keys}
                metrics = {key: float(row[key]) for key in ("acl_us", "kernel_us", "kernel_start_us")}
            except (KeyError, ValueError, TypeError):
                continue
            data = fields | metrics
            chunk, server, rank, round_id = (fields[key] for key in ("chunk", "server", "rank", "round"))
            if ((chunk, server) in expected and fields["cores"] == 40 and rank // 8 == server and
                0 <= round_id < 20 and fields["iteration"] == 5 + round_id and
                all(math.isfinite(value) and value > 0 for value in metrics.values())):
                groups.setdefault((chunk, server), {})[rank, round_id] = data
    checkpoints.update({key: list(samples.values()) for key, samples in groups.items() if len(samples) == 160})
print(f"reused mode={mode} batches={len(checkpoints)}", flush=True)

def save_samples():
    samples = [row for wave in sorted(checkpoints) for row in checkpoints[wave]]
    if not samples:
        return samples
    target = output / "rank-times.csv"
    pending = target.with_suffix(".part")
    with pending.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=samples[0].keys())
        writer.writeheader()
        writer.writerows(samples)
    pending.replace(target)
    return samples

for chunk, server in sorted(expected - checkpoints.keys()):
    options = SimpleNamespace(binary=Path(binary), dispatch_ep=64, devices=list(range(8)), tokens=8192,
        hidden=7168, topk=6, experts=256, routes=None, warmup=5, rounds=20, domain=209,
        msprof=shutil.which("msprof"), idle_timeout=int(timeout), case_timeout=420)
    options.output = Path(tempfile.mkdtemp(prefix=f"batch-{chunk}-server-{server}-", dir=output))
    checkpoints[chunk, server] = list(bench.launch_wave(options, "reduce", chunk, 40, [server]))
    save_samples()
    print(f"completed mode={mode} chunk={chunk} server={server}", flush=True)

samples = save_samples()
assert len(samples) == 6400
cases = []
for chunk in bench.CHUNKS:
    corresponding = [row for row in samples if row["chunk"] == chunk]
    cases.append({"chunk": chunk, "cores": 40,
                  "acl_us": bench.statistics_by_round(corresponding, "acl_us"),
                  "kernel_us": bench.statistics_by_round(corresponding, "kernel_us")})
(output / "report.json").write_text(json.dumps({"mode": "reduce", "dispatch_ep": 64,
    "combine_ep": 8, "warmup": 5, "rounds": 20, "cases": cases, "selected_rounds": bench.selected_rounds(samples)}))
"""


def ssh_ready(ssh, config):
    deadline = time.monotonic() + config["connect_window"]
    while time.monotonic() < deadline:
        try:
            p = subprocess.run(ssh + [f"python3 - {ROOT}/{CAMPAIGN}"], input=RECONCILE.encode(),
                               capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            print(json.dumps({"stage": "connect", "status": "timeout"}))
        else:
            if p.returncode == 0:
                audit = json.loads(p.stdout)
                print(json.dumps({"stage": "reconcile", **audit}))
                if not audit["active"]:
                    return True
            else:
                error = p.stderr.decode(errors="replace").lower()
                known = ("connection refused", "connection closed", "connection reset", "no route to host",
                         "permission denied", "host key verification failed", "connection timed out")
                print(json.dumps({"stage": "connect", "exit": p.returncode,
                                  "errors": [item for item in known if item in error]}))
                if any(item in error for item in ("permission denied", "host key verification failed")):
                    break
        time.sleep(30)
    print(json.dumps({"stage": "recovery_window_expired"}))
    return False


def download(ssh, mode, local):
    final = local / f"{mode}.tar.gz"
    pending = final.with_suffix(".gz.part")
    with pending.open("wb") as stream:
        proc = subprocess.run(
            ssh + [f"tar -czf - -C {ROOT}/{CAMPAIGN}/resume/{mode} report.json rank-times.csv"],
            stdout=stream, stderr=subprocess.PIPE, timeout=120,
        )
    if proc.returncode:
        print(json.dumps({"stage": "download", "mode": mode, "exit": proc.returncode}))
        return
    with tarfile.open(pending) as archive:
        report = json.load(archive.extractfile("report.json"))
        sample_count = sum(1 for _ in archive.extractfile("rank-times.csv")) - 1
        assert sample_count == 6400
        assert [(row["chunk"], row["cores"]) for row in report["cases"]] == [(chunk, 40) for chunk in CHUNKS]
    pending.replace(final)
    print(json.dumps({"mode": mode, "revision": REVISION, "samples": sample_count, "cases": report["cases"],
                      "green_archive": str(final), "sha256": hashlib.sha256(final.read_bytes()).hexdigest()}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    config = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ssh = SSH + [config["host"]]
    if not ssh_ready(ssh, config):
        return
    checked("prepare_resume", ssh + [f"umask 077 && mkdir -p {ROOT}/{CAMPAIGN}/resume"], timeout=30)
    source_digest = fetch_source(ssh)
    worker = WORKER.split("subprocess.run([", 1)[0]
    worker = worker.replace("import subprocess", "import tempfile")
    worker = worker.replace('launcher = run / ("launcher-" + mode)\nlauncher.mkdir()',
                            'launcher = run / "resume" / ("launcher-" + mode)\nlauncher.mkdir(exist_ok=True)')
    worker += RESUME
    compile(worker, "<gateway40 recovery worker>", "exec")
    checked("upload_resume_worker", ssh + [f"umask 077 && cat > {ROOT}/{CAMPAIGN}/resume/worker.py"],
            input=worker.encode(), timeout=30)
    shell = REMOTE.replace('"$output/worker.py"', '"$output/resume/worker.py"')
    shell = shell.replace('>"$output/$mode.log" 2>&1 || rc=$?',
                          '2>&1 | tee "$output/resume/$mode.log" || rc=$?')
    shell = shell.replace('"$output/$mode.log"', '"$output/resume/$mode.log"')
    shell = shell.replace('build="$previous/build-$flag"',
                          'build="$previous/build-$flag"\n    if [[ -x "$output/build-$flag/src/moonep/combine_ht/tilexr_combine_ht_test" ]]; then\n        build="$output/build-$flag"\n    fi')
    command = "bash -s -- " + shlex.join((REVISION, CAMPAIGN, str(config["idle_timeout"]), source_digest))
    proc = subprocess.run(ssh + [command], input=shell.encode(), capture_output=True, timeout=config["timeout"])
    lines = proc.stdout.decode(errors="replace").splitlines()
    print(json.dumps({"stage": "remote_finished", "exit": proc.returncode, "stderr_bytes": len(proc.stderr)}))
    progress = [line for line in lines if re.fullmatch(r"(?:build_(?:off|on)=(?:pass|fail|reused)|mode=(?:off|on) rc=\d+|reused mode=(?:off|on) batches=\d+)", line)]
    for line in progress:
        print(line)
    local = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CrossZone" / "tilexr" / CAMPAIGN
    local.mkdir(parents=True, exist_ok=True)
    for mode in ("off", "on"):
        if f"mode={mode} rc=0" in lines:
            download(ssh, mode, local)


if __name__ == "__main__":
    try:
        main()
    except StageFailure:
        pass
    except subprocess.TimeoutExpired:
        print(json.dumps({"stage": "gateway40_recovery_timeout"}))
