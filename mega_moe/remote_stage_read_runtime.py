#!/usr/bin/env python3
"""复用构建产物生成 READ 任务表，打包或校验部署。"""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

root = Path(sys.argv[1])
mode = sys.argv[2]
report = {"stage": mode, "revision": sys.argv[3], "status": "FAIL"}
try:
    if mode == "verify":
        subprocess.run(["tar", "-xzf", str(root / "runtime.tar.gz"), "-C", str(root)], check=True, timeout=60)
    summary = json.loads((root / "build-summary.json").read_text())
    assert summary["status"] == "PASS" and summary["revision"] == report["revision"]
    for build in summary["builds"]:
        install = root / ("install-" + build["profile"].lower())
        for name, digest in build["artifact_sha256"].items():
            assert hashlib.sha256((install / name).read_bytes()).hexdigest() == digest
    report["artifacts_match_build"] = True
    if mode == "prepare":
        plans = root / "plans"
        plans.mkdir(exist_ok=True)
        args = sys.argv[4:]
        if not args:
            cases = [("1", "1", "single")]
        elif ":" in args[0]:
            cases = [case.split(":") for case in args]
        else:
            cases = [(*args, "single")]
        by_geometry = {}
        for rows, k, submit in cases:
            assert rows.isascii() and rows.isdigit() and k in "123456" and len(k) == 1
            assert submit in ("single", "batch", "coalesce")
            name = f"read-{rows}-k{k}-{submit}.json"
            command = ["python3", str(root / "source/tools/urma_coalesce_bench/plan.py"),
                "--pair-tokens", rows, "--k", k, "--groups-per-db", "1", "--aiv", "1",
                "--six-port", "0", "--direction", "read", "--submit", submit, "--output", str(plans / name)]
            p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
            (plans / (name + ".log")).write_bytes(p.stdout)
            assert p.returncode == 0
            plan = json.loads((plans / name).read_text(encoding="utf-8"))
            assert plan.pop("submit") == submit
            assert by_geometry.setdefault((rows, k), plan) == plan
        subprocess.run(["tar", "-czf", str(root / "runtime.tar.gz"), "-C", str(root),
            "install-off", "plans", "build-summary.json", "source-manifest.json"], check=True, timeout=60)
        report["archive_sha256"] = hashlib.sha256((root / "runtime.tar.gz").read_bytes()).hexdigest()
        report["archive_bytes"] = (root / "runtime.tar.gz").stat().st_size
        report["read_plans"] = len(cases)
    else:
        prefix = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || exit; '
        for profile in ["off"]:
            install = root / ("install-" + profile)
            cmd = prefix + 'export LD_LIBRARY_PATH=' + shlex.quote(str(install / "lib")) + \
                ':/usr/local/Ascend/driver/lib64/driver:"${LD_LIBRARY_PATH:-}"; ldd ' + shlex.quote(str(install / "bin/tilexr_urma_coalesce"))
            p = subprocess.run(["bash", "-c", cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
            text = p.stdout.decode("utf-8", "replace")
            (root / ("deployed-" + profile + "-ldd.log")).write_text(text)
            assert p.returncode == 0 and "not found" not in text and "/devlib/" not in text
            report[profile + "_runtime_dependencies"] = "PASS"
    report["status"] = "PASS"
except Exception as exc:
    report["error_type"] = type(exc).__name__
(root / ("runtime-" + mode + "-summary.json")).write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(json.dumps(report, ensure_ascii=False))
raise SystemExit(0 if report["status"] == "PASS" else 2)
