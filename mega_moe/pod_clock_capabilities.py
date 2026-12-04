#!/usr/bin/env python3
"""检查 Pod 上 TileXR RDMA 时钟的构建和运行前提，不启动设备任务。"""
import json
import logging
from pathlib import Path
from pod_common import connect
from pod_deploy_build import REVISION
from pod_pair13 import remote_json

REMOTE_PROBE = r'''
import json
from pathlib import Path
import re
import shutil
import subprocess


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def query(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return None


device_root = Path("/sys/class/infiniband")
devices = []
for device in sorted(device_root.glob("*"))[:32]:
    ports = []
    for port in sorted((device / "ports").glob("*"))[:8]:
        types = port / "gid_attrs/types"
        gids = [entry.name for entry in sorted(types.glob("*"))[:256]
                if read(entry) == "RoCE v2" and read(port / "gids" / entry.name) not in
                (None, "0000:0000:0000:0000:0000:0000:0000:0000")]
        ports.append({"port": port.name, "state": read(port / "state"),
                      "link_layer": read(port / "link_layer"), "rocev2_gid_indices": gids[:32]})
    devices.append({"name": device.name, "ports": ports})
cache = read(Path("/tmp/mega-moe-59264a68-8abf0a7e/build-off/CMakeCache.txt"))
keys = {"TILEXR_BUILD_RDMA", "TILEXR_HAVE_IBVERBS_HEADER", "TILEXR_HAVE_IBV_EXTEND_HEADER", "TILEXR_IBV_EXTEND_INCLUDE"}
build = {line.split(":", 1)[0]: line.split("=", 1)[1] for line in (cache or "").splitlines()
         if "=" in line and line.split(":", 1)[0] in keys}
libs = query(["ldconfig", "-p"])
lib_names = sorted(set(re.findall(r"\blibibv(?:erbs|_extend)\.so(?:\.[0-9.]+)?\b", libs.stdout))) if libs and libs.returncode == 0 else None
occ = query(["npu-smi", "info", "-t", "proc-mem", "-i", "0"])
idle = (occ is not None and occ.returncode == 0 and re.search(r"NPU ID\s*:\s*0\b", occ.stdout)
        and "No process in device." in occ.stdout and "Process id" not in occ.stdout)
print(json.dumps({"infiniband_sysfs_present": device_root.is_dir(), "verbs_devices": devices,
                  "verbs_library_names": lib_names, "rdma_build_cache": build,
                  "device0_idle_observed": bool(idle), "device0_query_exit": occ.returncode if occ else None}))
'''


def main():
    logging.disable(logging.CRITICAL)
    results = []
    for index in (0, 1):
        client = None
        result = {"host_index": index}
        try:
            client = connect(index)
            result.update(remote_json(client, REMOTE_PROBE))
        except Exception as exc:
            result["error_type"] = type(exc).__name__
        finally:
            if client is not None:
                client.close()
        results.append(result)
        print(json.dumps(result))
    root = Path.cwd() / "urma-bench" / REVISION
    (root / "clock-capability-inventory.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
