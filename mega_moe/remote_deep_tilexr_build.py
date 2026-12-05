#!/usr/bin/env python3
"""验证固定 Deep 源码归档并构建设备 ELF/Host 扩展，不创建 NPU communicator。"""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile


def main():
    root = Path(sys.argv[1]).resolve()
    manifest = json.loads((root / "manifest.json").read_text())
    report = {"revision": manifest["revision"], "tree": manifest["tree"], "status": "FAIL"}
    stage = "verify_archive"
    try:
        archive = root / "source.tar.gz"
        assert sha256(archive.read_bytes()).hexdigest() == manifest["sha256"]
        source = root / "source"
        source.mkdir(exist_ok=True)
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                assert (source / member.name).resolve().is_relative_to(source.resolve())
                assert member.isfile() or member.isdir()
            tar.extractall(source, filter="data")
        stage = "compile"
        build = root / "build"
        python = manifest.get("python", "/home/anaconda3/envs/dsv4_bf16/bin/python3")
        assert python in ("/home/anaconda3/envs/dsv4_bf16/bin/python3", "/home/anaconda3/envs/lmy_kimi_a5/bin/python3")
        argv = [python, str(source / "tests/tilexr_urma_bench/build.py"), "--output", str(build),
                "--sdk", "/usr/local/Ascend/cann-9.2.0"]
        log = root / "build.log"
        with log.open("wb") as stream:
            result = subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT, timeout=1400)
        report["build_exit"] = result.returncode
        if result.returncode:
            paths = [log, build / "device-build.log"]
            excerpts = []
            for path in paths:
                if path.is_file():
                    lines = path.read_text(errors="replace").splitlines()
                    first = next((i for i, line in enumerate(lines) if re.search(
                        r"error:|undefined reference|RuntimeError:|ModuleNotFoundError:|ImportError:", line)), len(lines))
                    excerpts.extend(line[:500] for line in lines[first:] if re.search(
                        r"error:|note:|undefined reference|RuntimeError:|ModuleNotFoundError:|ImportError:", line))
            report["failure_excerpt"] = excerpts[:7]
            raise RuntimeError("BUILD_FAILED")
        stage = "verify_artifacts"
        native = json.loads((build / "build.json").read_text())
        assert native["status"] == "PASS"
        files = [build / "bench.o", Path(native["extension"])]
        report.update(status="PASS", artifacts={p.name: sha256(p.read_bytes()).hexdigest() for p in files},
                      torch=native["torch"], torch_npu=native["torch_npu"], python=python,
                      python_version=list(sys.version_info[:2]), npu_work_started=False)
    except Exception as error:
        report.update(stage=stage, error_type=type(error).__name__)
    (root / "build-summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
