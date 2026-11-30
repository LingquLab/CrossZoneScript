"""Replay the archived 0/1 operators with the requested simulator log levels."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from sst_green_image import IMAGE_ID, copy_layers, run_image


ARCHIVE = Path("/opt/tilexr-alltoall-sst-replay-bhfh4gi1/alltoall-sst-replay.zip")
LOG_LEVEL = re.compile(r"(?m)^([ \t]*(?:log_level|verbose):[ \t]*(?:&\w+[ \t]+)?)[0-9]+(?=[ \t]*(?:#|$))")
OUTPUT_NAMES = frozenset(("bin", "OUTPUT", "dumps", "runs", "execution.json", "runner.log",
                          "library_load_observations.json", "queue_end_state.json", "sdma-loader-status.json",
                          "run-started.json", ".run.lock", ".execution.lock"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def manifest_levels(suite):
    counts = {"UBusSim": 0, "V310": 0}
    manifest = suite / "manifest.json"
    manifest_data = json.loads(manifest.read_text()) if manifest.is_file() else None
    for path in sorted(suite.rglob("*.yml")):
        relative = path.relative_to(suite)
        if relative.parts[0] == "UBusSim_config":
            subsystem, level = "UBusSim", 2
        elif relative.parts[0] == "v310_config":
            subsystem, level = "V310", 0
        else:
            continue
        text = path.read_text()
        updated, count = LOG_LEVEL.subn(lambda match: match[1] + str(level), text)
        counts[subsystem] += count
        if updated != text:
            path.write_text(updated)
            if manifest_data and relative.as_posix() in manifest_data["files"]:
                manifest_data["files"][relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not all(counts.values()):
        raise ValueError(f"No logging fields found for a simulator component: {counts}")
    if manifest_data:
        write_json(manifest, manifest_data)
    return counts


def prepare_case(archive, group, suite_name, work):
    group_path = f"cases/{group['name']}/"
    suite_path = f"{group_path}{suite_name}/"
    for member in archive.infolist():
        if not member.filename.startswith(group_path) or member.is_dir():
            continue
        path = Path(member.filename.removeprefix(group_path))
        if member.filename.startswith(suite_path):
            relative = member.filename.removeprefix(suite_path).split("/", 1)[0]
            if relative in OUTPUT_NAMES:
                continue
        elif not path.parts[0].endswith("-environment"):
            continue
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, target.open("wb") as destination:
            shutil.copyfileobj(source, destination)
    return work / suite_name


def run_case(name, suite_name, timeout_override=None):
    work = Path(tempfile.mkdtemp(prefix=f"tilexr-sst-switch-{name}-", dir="/opt"))
    report = {"bind": str(work), "group": name, "suite": suite_name, "image": IMAGE_ID}
    try:
        with ZipFile(ARCHIVE) as archive:
            manifest = json.loads(archive.read("replay-cases.json"))
            group, = [group for group in manifest["groups"] if group["name"] == name]
            case, = [case for case in group["cases"] if case["suite"] == suite_name]
            suite = prepare_case(archive, group, suite_name, work)
        report["levels"] = manifest_levels(suite)
        threads = case["threads"]
        timeout = timeout_override or case["simulation_timeout"]
        report.update(threads=threads, timeout=timeout, sha256=case["object_sha256"])
        if suite_name.startswith("suites/"):
            command = ["/bin/bash", "-lc", 'source /opt/sim/cann-env.sh && source /opt/sim/sst-env.sh && '
                       'cd "$1" && exec timeout "$2" sst -n "$3" ./test_UBusSim.py',
                       "memory", "/work/" + suite_name, str(timeout), str(threads)]
        else:
            command = ["python3", "-B", f"/work/{suite_name}/case_tools.py", "run",
                       "--threads", str(threads), "--timeout", str(timeout)]
        report["stage"] = "running"
        write_json(work / "handoff.json", report)
        exit_code, launcher = run_image(work, command, work / "console.log", timeout + 90)
        report.update(exit=exit_code, launcher=launcher)
        runs = sorted((suite / "runs").glob("*/run.json"))
        report["run"] = str(runs[0].relative_to(work)) if len(runs) == 1 else None
        if report["run"]:
            result = json.loads(runs[0].read_text())
            report.update(sst_exit=result.get("returncode"), state=result.get("status"),
                          validation=result.get("validation", {}).get("status"),
                          error=str(result.get("error", ""))[:180])
        else:
            report["console_tail"] = (work / "console.log").read_bytes()[-400:].decode(errors="replace").splitlines()[-3:]
        report["stage"] = "finished"
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        report.update(stage="error", error=str(error)[:240])
    write_json(work / "handoff.json", report)
    return report


def main():
    request = json.loads(Path(sys.argv[1]).read_text())
    if request.get("check"):
        if request.get("copy_image"):
            copy_layers()
        with tempfile.TemporaryDirectory(prefix="tilexr-sst-minidemo-test-", dir="/opt") as path:
            work = Path(path)
            log = work / "test.log"
            command = ["/bin/bash", "-lc", "source /opt/sim/sst-env.sh && sst --version"]
            code, launcher = run_image(work, command, log, 35)
            result = {"exit": code, "launcher": launcher, "tail": log.read_text(errors="replace").splitlines()[-3:]}
    elif "batch" in request:
        entries = request["batch"]
        with ThreadPoolExecutor(max_workers=min(3, len(entries))) as pool:
            jobs = [pool.submit(run_case, item["group"], item["suite"], item.get("timeout")) for item in entries]
            result = [job.result() for job in jobs]
    else:
        result = run_case(request["group"], request["suite"], request.get("timeout"))
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
