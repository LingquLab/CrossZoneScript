#!/usr/bin/env python3
"""复用构建产物生成小规模任务，打包或校验部署，并采集 Hydra 手动启动命令。"""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

root = Path(sys.argv[1])
mode = sys.argv[2]
report = {"stage": mode, "revision": "8abf0a7e2e23ec472ae02afeaa53a45594f26563", "status": "FAIL"}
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
        for direction in ["read", "write"]:
            for submit in ["single", "batch", "coalesce"]:
                name = direction + "-13-k4-" + submit + ".json"
                command = ["python3", str(root / "source/tools/urma_coalesce_bench/plan.py"),
                    "--pair-tokens", "13", "--k", "4", "--groups-per-db", "1", "--aiv", "1",
                    "--six-port", "0", "--direction", direction, "--submit", submit, "--output", str(plans / name)]
                p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
                (plans / (name + ".log")).write_bytes(p.stdout)
                assert p.returncode == 0
        subprocess.run(["tar", "-czf", str(root / "runtime.tar.gz"), "-C", str(root),
            "install-off", "install-on", "plans", "build-summary.json", "source-manifest.json"], check=True, timeout=60)
        report["archive_sha256"] = hashlib.sha256((root / "runtime.tar.gz").read_bytes()).hexdigest()
        report["archive_bytes"] = (root / "runtime.tar.gz").stat().st_size
        # 不启动代理或设备工作，仅收集 manual launcher 给出的命令；8 秒后结束等待。
        cmd = ["timeout", "8", "/home/anaconda3/bin/mpiexec", "-launcher", "manual", "-hosts",
               ",".join(sys.argv[3:5]), "-ppn", "1", "-n", "2", "/bin/true"]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=12)
        (root / "hydra-manual-discovery.log").write_bytes(p.stdout)
        report["manual_launcher_discovery"] = {"exit": p.returncode, "output": p.stdout[:8000].decode("utf-8", "replace"),
                                                "device_workload_started": False}
    else:
        prefix = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || exit; '
        for profile in ["off", "on"]:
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
