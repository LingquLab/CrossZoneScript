"""Install and audit the same wheel in each task-local venv; no device launch."""
import hashlib
import json
import os
import pathlib
import subprocess

from remote_prepare import BASE, SHA


def main():
    report = json.loads((BASE / "wheel-result.json").read_text())
    assert report["revision"] == SHA
    wheel = pathlib.Path(report["wheel"])
    assert wheel.parent == BASE / "wheels"
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == report["wheel_sha256"]
    python = BASE / ".venv/bin/python"
    with (BASE / "install-wheel.stdout").open("wb") as out, (BASE / "install-wheel.stderr").open("wb") as err:
        subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--force-reinstall", str(wheel)], cwd=BASE, stdout=out, stderr=err, timeout=120, check=True)
    code = """import hashlib,json,pathlib,torch,torch_npu,deep_ep
from deep_ep._native import require_native
native=require_native('RDMA dispatch-only preflight')
directory=pathlib.Path(deep_ep.__file__).parent
info=json.loads((directory/'_build_info.json').read_text())
assert native.low_latency_implementation == 'ndr-hns1825'
assert native.low_latency_rdma_enabled
assert callable(native.dispatch_low_latency)
print(json.dumps({'package':str(directory),'source_sha256':info['source_sha256'],'implementation':native.low_latency_implementation,'rdma_compiled':bool(native.low_latency_rdma_enabled),'core_config':native.low_latency_core_config(),'build_info_sha256':hashlib.sha256((directory/'_build_info.json').read_bytes()).hexdigest()}))
"""
    installed = json.loads(subprocess.check_output([str(python), "-c", code], cwd=BASE, text=True, timeout=90))
    print(json.dumps({"installed": True, "revision": SHA, "wheel_sha256": report["wheel_sha256"], **installed}), flush=True)


if __name__ == "__main__":
    main()
