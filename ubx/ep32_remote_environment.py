"""Read only the toolchain, NIC mapping and requested NPU occupancy fields."""
import concurrent.futures
import glob
import json
import pathlib
import platform
import re
import shutil
import socket
import subprocess


def query(argv, limit=3500):
    try:
        p = subprocess.run(argv, text=True, capture_output=True, timeout=12)
        return {"exit": p.returncode, "out": p.stdout[:limit], "error": p.stderr[:400]}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"exit": None, "error": type(e).__name__}


def occupancy(device):
    r = query(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)], 18000)
    state = "indeterminate"
    if r["exit"] == 0:
        text = r["out"]
        if re.search(r"Process id\s*:", text):
            state = "busy"
        elif re.search(r"NPU ID\s*:\s*" + str(device) + r"(?:\s|$)", text):
            state = "idle"
    return {"device": device, "state": state, "query_exit": r["exit"]}


roots = [pathlib.Path(p) for p in glob.glob("/usr/local/Ascend/ascend-toolkit/*") if pathlib.Path(p).is_dir()]
metadata = []
for root in roots:
    if not ((root / "set_env.sh").is_file() or (root / "bin").is_dir()):
        continue
    versions = []
    candidates = [root / "version.cfg", root / "version.info"]
    candidates += list(root.glob("*-linux/ascend_toolkit_install.info"))
    candidates += list(root.glob("*-linux/version.info"))
    for p in candidates:
        if p.is_file():
            lines = p.read_text(errors="replace").splitlines()
            versions.append({"file": str(p), "lines": lines[:20]})
    metadata.append({"root": str(root), "real": str(root.resolve()), "versions": versions})
nics = []
for p in sorted(pathlib.Path("/sys/class/infiniband").glob("*")):
    nics.append({"name": p.name, "pci_device": (p / "device").resolve().name})
headers = [p for p in ["/usr/local/Ascend/driver/include/ibv_extend.h", "/usr/include/ibv_extend.h",
    "/usr/include/infiniband/ibv_extend.h", "/usr/local/include/ibv_extend.h"] if pathlib.Path(p).is_file()]
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    devices = list(pool.map(occupancy, range(16)))
result = {"hostname": socket.gethostname(), "architecture": platform.machine(), "toolkits": metadata,
    "npu_list": query(["npu-smi", "info", "-l"], 6000),
    "npu_mapping": query(["npu-smi", "info", "-m"], 6000),
    "board0": query(["npu-smi", "info", "-t", "board", "-i", "0"], 3000),
    "devices": devices, "nics": nics, "ibv_extend_headers": headers,
    "compiler": query(["g++", "--version"], 200), "cmake": query(["cmake", "--version"], 200)}
assert len(devices) == 16
print(json.dumps(result, ensure_ascii=False))
