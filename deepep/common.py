"""Bounded EXEC helpers for this session's two DeepEP test hosts."""
import hashlib
import json
import pathlib
import shlex
import subprocess

SESSION = "f64d4494-df67-4390-94f1-cee9a1436f69"
SHA = "43c24267634dd577247396298ff64306a173e843"
HOSTS = ("90.90.93.83", "90.90.93.86")
BASE = "/root/cross-zone/" + SESSION
REPO = pathlib.Path(r"D:\7_server_check\crose-zone\DeepEP")
ARTIFACTS = REPO.parent / ("DeepEP-test-" + SHA[:12])
LOGS = pathlib.Path.cwd() / "deepep-logs"
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]


def emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def digest(path):
    result = hashlib.sha256()
    with pathlib.Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def run(argv, label, timeout, cwd=None):
    LOGS.mkdir(exist_ok=True, parents=True)
    status = {"stage": label}
    try:
        with (LOGS / (label + ".stdout")).open("wb") as out, (LOGS / (label + ".stderr")).open("wb") as err:
            completed = subprocess.run(argv, cwd=cwd, stdout=out, stderr=err, timeout=timeout)
        status["exit_code"] = completed.returncode
    except subprocess.TimeoutExpired:
        status["error"] = "timeout; inspect effects before retry"
    (LOGS / (label + ".json")).write_text(json.dumps(status), encoding="utf-8")
    if status.get("exit_code") != 0:
        raise RuntimeError(label + " did not complete; saved logs retained")
    return (LOGS / (label + ".stdout")).read_text(encoding="utf-8", errors="replace")


def ssh(host, command, label, timeout):
    return run(["ssh", *SSH_OPTIONS, "root@" + host, command], label, timeout)


def scp(host, source, destination, label, timeout=180, recursive=False):
    return run(["scp", *SSH_OPTIONS, *(["-r"] if recursive else []), str(source), "root@" + host + ":" + destination], label, timeout)


def remote_python(host, entry, label, timeout):
    command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/" + entry)
    return ssh(host, "timeout " + str(timeout) + "s bash -c " + shlex.quote(command), label, timeout + 25)
