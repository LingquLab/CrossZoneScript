#!/usr/bin/env python3
"""核对候选归档，在专用目录构建 OFF 版并记录首个失败阶段和产物哈希。"""
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile


def main():
    root = Path(sys.argv[1]).resolve()
    hybrid = sys.argv[2:] == ["hybrid"]
    sgl = hybrid or sys.argv[2:] == ["sgl"]
    manifest = json.loads((root / "source-manifest.json").read_text())
    result = {"revision": manifest["revision"], "tree": manifest["tree"], "status": "FAIL", "builds": []}
    stage = "source_verification"
    try:
        for archive in manifest["archives"]:
            path = root / archive["file"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != archive["sha256"]:
                raise RuntimeError("ARCHIVE_HASH_MISMATCH")
            dest = root / archive["destination"]
            dest.mkdir(parents=True, exist_ok=True)
            with tarfile.open(path) as tar:
                # 拒绝绝对路径、路径穿越、链接及特殊文件，源文件来自固定 Git archive。
                for member in tar.getmembers():
                    target = (dest / member.name).resolve()
                    if not target.is_relative_to(dest.resolve()) or not (member.isfile() or member.isdir()):
                        raise RuntimeError("UNSAFE_ARCHIVE_ENTRY")
                tar.extractall(dest, filter="data")
        source = root / "source"
        logs = root / "build-logs"
        logs.mkdir(exist_ok=True)
        prefix = ("set -eo pipefail; source /usr/local/Ascend/ascend-toolkit/set_env.sh; cd " +
                  shlex.quote(str(source)) + "; source scripts/common_env.sh; ")
        for mode in ["OFF"]:
            build, install = root / ("build-" + mode.lower()), root / ("install-" + mode.lower())
            row = {"profile": mode, "revision": manifest["revision"], "stages": {}}
            result["builds"].append(row)
            config = ["cmake", "-S", str(source), "-B", str(build),
                "-DCMAKE_INSTALL_PREFIX=" + str(install), "-DCMAKE_INSTALL_LIBDIR=lib",
                "-DBUILD_TESTING=OFF", "-DTILEXR_BUILD_UNITEST=OFF", "-DTILEXR_BUILD_TESTS=OFF",
                "-DTILEXR_BUILD_DIAGNOSTICS=ON", "-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950"]
            if not sgl:
                config.extend(["-DTILEXR_BUILD_URMA_COALESCE_BENCH=ON", "-DTILEXR_URMA_COALESCE_PROFILE=" + mode])
            build_command = ["cmake", "--build", str(build), "-j8"]
            if not sgl:
                build_command.extend(["--target", "tilexr_urma_coalesce"])
            commands = [("configure", config, 90),
                ("build", build_command, 360),
                ("install", ["cmake", "--install", str(build)], 60)]
            if sgl:
                bench = source / "tools/urma_coalesce_bench"
                bench_build = root / "sgl-build"
                commands.extend([
                    ("sgl-configure", ["cmake", "-S", str(bench), "-B", str(bench_build),
                                       f"-DTILEXR_INSTALL={install}"], 90),
                    ("sgl-build", ["cmake", "--build", str(bench_build), "--target",
                                   "urma_hybrid_bench" if hybrid else "urma_bench", "-j8"], 240),
                ])
            for name, argv, budget in commands:
                stage = mode + ":" + name
                log = logs / (mode.lower() + "-" + name + ".log")
                with log.open("wb") as stream:
                    p = subprocess.run(["bash", "-c", prefix + shlex.join(argv)],
                                       stdout=stream, stderr=subprocess.STDOUT, timeout=budget)
                row["stages"][name] = p.returncode
                if p.returncode:
                    lines = log.read_text(errors="replace").splitlines()
                    selected = [x[:300] for x in lines if re.search(r"error:|fatal error|undefined reference|CMake Error|FAILED", x, re.I)][:8]
                    result["failure_excerpt"] = selected or [x[:300] for x in lines[-8:]]
                    raise RuntimeError("BUILD_STAGE_FAILED")
            stage = mode + ":installed_artifacts"
            if sgl:
                files = ["install-off", "sgl-build/" + ("urma_hybrid_bench" if hybrid else "urma_bench"),
                         "sgl-build/" + ("urma_hybrid_kernel.o" if hybrid else "urma_coalesce_kernel.o"),
                         "source/tools/urma_coalesce_bench/run.py"]
                if hybrid:
                    files.append("source/tools/urma_coalesce_bench/run_hybrid_dispatch.py")
                paced = "source/tools/urma_coalesce_bench/run_paced_batch.py"
                if (root / paced).is_file():
                    files.append(paced)
                archive = root / "sgl-runtime.tar.gz"
                subprocess.run(["tar", "-czf", str(archive), "-C", str(root), *files],
                               check=True, capture_output=True, timeout=90)
                row["archive_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
                continue
            artifacts = ["bin/tilexr_urma_coalesce", "lib/libtile-comm.so", "lib/libtilexr-diagnostics.so",
                         "lib/tilexr/kernels/tilexr_urma_coalesce.o", "lib/tilexr/kernels/tilexr_diagnostics_op.o"]
            row["artifact_sha256"] = {name: hashlib.sha256((install / name).read_bytes()).hexdigest() for name in artifacts}
            ld = subprocess.run(["bash", "-c", prefix + "export LD_LIBRARY_PATH=" + shlex.quote(str(install / "lib")) +
                ':"${LD_LIBRARY_PATH:-}"; ldd ' + shlex.quote(str(install / "bin/tilexr_urma_coalesce"))],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
            text = ld.stdout.decode("utf-8", "replace")
            (logs / (mode.lower() + "-ldd.log")).write_text(text)
            row["runtime_link_check"] = ld.returncode == 0 and "not found" not in text and "/devlib/" not in text and "/driver/lib64/driver/libascend_hal.so" in text
            if not row["runtime_link_check"]:
                raise RuntimeError("RUNTIME_LINK_CHECK_FAILED")
        result["status"] = "PASS"
    except Exception as exc:
        result.update(first_failure_stage=stage, error_type=type(exc).__name__)
    (root / "build-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
