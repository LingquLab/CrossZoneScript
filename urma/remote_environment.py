"""Read-only environment inventory; never launches an NPU kernel."""
import glob
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess

report = {"probe": "urma-read-environment-v1", "architecture": platform.machine(),
          "npu_test_run": False, "occupancy_checked": False}
exe = shutil.which("npu-smi")
if not exe:
    exe = next((p for p in ("/usr/local/sbin/npu-smi", "/usr/local/Ascend/driver/tools/npu-smi") if Path(p).is_file()), None)
report["npu_smi_present"] = bool(exe)
if exe:
    try:
        proc = subprocess.run([exe, "info"], capture_output=True, text=True, timeout=20)
        lines = []
        for line in proc.stdout.splitlines():
            if re.search(r"process|进程", line, re.I):
                break
            if line.startswith(("+", "|")):
                lines.append(line)
        report["npu"] = {"exit_code": proc.returncode, "device_summary": "\n".join(lines)[:5000]}
    except subprocess.TimeoutExpired:
        report["npu"] = {"status": "TIMEOUT"}
report["urma_devices"] = sorted(glob.glob("/dev/uburma*"))[:32]
report["toolkits"] = []
seen = set()
for value in ("/usr/local/Ascend/ascend-toolkit/latest", "/usr/local/Ascend/cann/latest", "/usr/local/Ascend/latest"):
    root = Path(value).resolve()
    if not root.is_dir() or root in seen:
        continue
    seen.add(root)
    item = {"root": str(root), "versions": [], "headers": []}
    for rel in ("version.cfg", "version.info", "aarch64-linux/ascend_toolkit_install.info", "x86_64-linux/ascend_toolkit_install.info"):
        path = root / rel
        if path.is_file():
            item["versions"].extend(line for line in path.read_text(errors="replace").splitlines() if re.match(r"^\s*[A-Za-z0-9_.-]*version\s*=", line, re.I))
    for rel in ("include/pto/comm/async/urma/urma_types.hpp", "include/ascendc/include/adv_api/hcomm/hcomm.h", "include/hcomm/hcomm_primitives.h"):
        path = root / rel
        if path.is_file():
            data = path.read_text(errors="replace")
            item["headers"].append({"file": rel, "symbols": [s for s in ("ReadNbi", "HcommReadNbi", "UrmaSgeCtx", "sgeNum") if s in data]})
    item["versions"] = item["versions"][:12]
    report["toolkits"].append(item)
report["tools_present"] = {name: bool(shutil.which(name)) for name in ("bisheng", "cmake", "g++", "python3", "urma_admin")}
print(json.dumps(report, ensure_ascii=False))
