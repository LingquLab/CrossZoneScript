#!/usr/bin/env python3
"""打包或校验固定 Deep 构建；不创建 communicator，不占用 NPU。"""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
import tarfile


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    action, directory, revision, tree = sys.argv[1:5]
    root = Path(directory).resolve()
    files = ("build/bench.o", "build/ds_tilexr_urma_bench_native.so", "build/build.json",
             "source/tests/tilexr_urma_bench/run.py")
    if action == "pack":
        report = json.loads((root / "build-summary.json").read_text())
        assert report["status"] == "PASS" and report["revision"] == revision and report["tree"] == tree
        assert all(digest(root / "build" / name) == value for name, value in report["artifacts"].items())
        manifest = {"revision": revision, "tree": tree,
                    "files": {name: digest(root / name) for name in files}}
        (root / "runtime-manifest.json").write_text(json.dumps(manifest))
        archive = root / "runtime.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name in (*files, "runtime-manifest.json"):
                assert (root / name).is_file() and not (root / name).is_symlink()
                tar.add(root / name, arcname=name, recursive=False)
        print(json.dumps({"sha256": digest(archive), "files": manifest["files"]}))
    elif action == "deploy":
        archive = root / "runtime.tar.gz"
        assert digest(archive) == sys.argv[5]
        with tarfile.open(archive) as tar:
            assert set(tar.getnames()) == {*files, "runtime-manifest.json"}
            assert all(m.isfile() and (root / m.name).resolve().is_relative_to(root) for m in tar.getmembers())
            tar.extractall(root, filter="data")
        manifest = json.loads((root / "runtime-manifest.json").read_text())
        assert manifest["revision"] == revision and manifest["tree"] == tree
        assert set(manifest["files"]) == set(files)
        assert all(digest(root / name) == value for name, value in manifest["files"].items())
        import torch
        import torch_npu
        assert torch.__version__ == "2.10.0+cpu" and torch_npu.__version__ == "2.10.0"
        spec = importlib.util.spec_from_file_location("ds_tilexr_urma_bench_native", root / files[1])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print(json.dumps({"status": "PASS", "artifacts_match": True, "extension_import": True,
                          "torch": torch.__version__, "torch_npu": torch_npu.__version__,
                          "npu_work_started": False}))
    else:
        raise ValueError("UNKNOWN_ACTION")


if __name__ == "__main__":
    main()
