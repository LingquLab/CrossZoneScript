"""Prepare an immutable MegaMoE baseline and audit offline dependencies; no NPU launch."""
import json
import os
from pathlib import Path
import subprocess

REMOTE = r'''
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

REV = "99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b"
SESSION = "a8c4635d-266c-430c-ba6a-c8f2f5c70aaa"
OPERATOR = "hapi-dhp"
JOB = "ma-job-a5cdf6eb-fc9e-4a56-b80c-fdceb800e7fe"
assert os.environ.get("MA_JOB_NAME") == JOB, "Wrong job"
root = Path("/mnt/sfsturbo/tilexr/workspaces") / OPERATOR
audit = root / "runs" / ("full5-99f2e41-" + SESSION) / "preparation"
audit.mkdir(parents=True, exist_ok=True)
lock = (audit / "prepare.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
local = Path("/tmp/tilexr") / OPERATOR / JOB / "full5-99f2e41"
local.mkdir(parents=True, exist_ok=True)
env = dict(os.environ, GIT_TERMINAL_PROMPT="0", PYTHONPYCACHEPREFIX=str(local / "pycache"))
report = {"revision": REV, "operator": OPERATOR, "job": JOB, "audit_dir": str(audit),
          "checked_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
          "npu_launched": False, "steps": []}

def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def command(label, argv, timeout=180, cwd=None):
    logfile = audit / (label + ".log")
    with logfile.open("wb") as out:
        p = subprocess.run(argv, stdout=out, stderr=subprocess.STDOUT, cwd=cwd,
                           env=env, stdin=subprocess.DEVNULL, timeout=timeout)
    row = {"step": label, "exit_code": p.returncode, "log": str(logfile)}
    report["steps"].append(row)
    return p.returncode

try:
    packages = [
        ("Ascend-cann-toolkit_9.3.0-beta.2_linux-aarch64.run",
         "abbde363176ed2bebcce0321952073c348bc7651cba49ae301878456f8710cfb"),
        ("Ascend-cann-950-ops_9.3.0-beta.2_linux-aarch64.run",
         "3261f23790c9fe9f8f5736b796aa1ef39762ac635aa3178e2c46b4b5adf95738"),
    ]
    report["packages"] = []
    for i, (name, expected) in enumerate(packages):
        path = Path("/mnt/sfsturbo/tilexr/shared/pkgs") / name
        assert path.is_file() and not path.is_symlink()
        assert path.stat().st_size <= 16 * 1024**3
        actual = sha(path)
        assert actual == expected, "Offline package bytes changed"
        code = command("package_check_" + str(i), ["bash", str(path), "--check"], timeout=240)
        row = {"path": str(path), "sha256": actual, "vendor_check_exit": code}
        text = (audit / ("package_check_" + str(i) + ".log")).read_text(errors="replace")
        row["check_tail"] = text.splitlines()[-6:]
        report["packages"].append(row)

    repo = root / "repos" / "DeepGEMM-Ascend-99f2e41"
    if not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".full5-source-", dir=repo.parent))
        assert command("git_init", ["git", "init", "--quiet", str(staging)]) == 0
        assert command("git_origin", ["git", "-C", str(staging), "remote", "add", "origin",
                                      "https://github.com/LingquLab/DeepGEMM-Ascend.git"]) == 0
        assert command("git_fetch", ["git", "-C", str(staging), "fetch", "--depth", "1", "origin", REV]) == 0
        assert command("git_checkout", ["git", "-C", str(staging), "checkout", "--detach", REV]) == 0
        staging.rename(repo)
    actual_rev = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], env=env, text=True).strip()
    assert actual_rev == REV, "Existing source has different revision"
    assert not subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], env=env, text=True).strip(), "Source not clean"
    report["source"] = {"path": str(repo), "revision": actual_rev, "clean": True}

    sdk_src = Path("/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk")
    sdk_dst = root / "installs" / "tilexr-sdk-2018be38c187"
    lib_rel = Path("lib64/libtile-comm.so")
    assert sha(sdk_src / lib_rel) == "2018be38c1871662901266291e04d8645ddcc8596ee89982912b23a3d7a67e01"
    if not sdk_dst.exists():
        sdk_dst.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".tilexr-sdk-", dir=sdk_dst.parent))
        shutil.copytree(sdk_src, staging, dirs_exist_ok=True, symlinks=False)
        staging.rename(sdk_dst)
    assert sha(sdk_dst / lib_rel) == sha(sdk_src / lib_rel), "SDK snapshot differs"
    report["tilexr_snapshot"] = {"path": str(sdk_dst), "lib_sha256": sha(sdk_dst / lib_rel)}

    assert command("launcher_cpu", ["bash", "tests/megamoe_pooled/run_full5_distributed.sh", "cpu"], cwd=repo, timeout=60) == 0
    cases = []
    for profile in [0, 1]:
        for bs in [32, 64, 128, 256, 512, 1024]:
            cases.append({"name": "ep64-bs%d-profile%d" % (bs, profile), "tokens": bs,
                          "nnodes": 8, "local_ranks": 8, "local_experts": 6, "topk": 6,
                          "shared": 1, "hidden": 5120, "intermediate": 2304,
                          "profile": profile, "verify": 1 if profile == 0 else 0,
                          "warmup": 5, "iterations": 25, "measured": 20,
                          "clock_align": 1, "cold_l2": 1,
                          "master_addr": "10.129.104.144", "master_port": 29700,
                          "domain": len(cases), "timeout": 300})
    plan = {"revision": REV, "session": SESSION, "operator": OPERATOR,
            "idle_stability_seconds": 10, "batch_cooldown_seconds": 60,
            "cann_target": "9.3.0-beta.2", "source": str(repo),
            "tilexr_prefix": str(sdk_dst), "cases": cases}
    (audit / "run_plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    report["case_count"] = len(cases)
    report["run_plan"] = str(audit / "run_plan.json")
    report["status"] = "PREPARED_CPU_ONLY" if all(p["vendor_check_exit"] == 0 for p in report["packages"]) else "PACKAGE_CHECK_FAILED"
except Exception as e:
    report["status"] = "PREPARATION_FAILED"
    report["error_type"] = type(e).__name__
    report["error"] = str(e)[:500]
finally:
    (audit / "prepare_result.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report))
raise SystemExit(0 if report.get("status") == "PREPARED_CPU_ONLY" else 1)
'''


def main():
    ssh = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/OpenSSH/ssh.exe"
    argv = [str(ssh), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new", "-i",
            "C:/Users/d00943142/.ssh/public_huabei3_fp8.pem", "-p", "31335",
            "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "python3 -"]
    result = subprocess.run(argv, input=REMOTE, capture_output=True, text=True, timeout=840)
    print(json.dumps({"gateway_exit": result.returncode, "error": result.stderr[:600]}))
    for line in result.stdout.splitlines():
        if line.startswith("{"):
            print(line)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
