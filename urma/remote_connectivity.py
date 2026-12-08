"""仅返回 SSH 所连节点的身份与有界设备清单，不启动 NPU 任务。"""
import glob
import json
from pathlib import Path
import platform
import shutil
import socket
import subprocess

report = {
    "probe": "pod-connectivity-v1",
    "hostname": socket.gethostname(),
    "architecture": platform.machine(),
    "npu_test_run": False,
    "occupancy_checked": False,
}
exe = shutil.which("npu-smi") or next((p for p in (
    "/usr/local/sbin/npu-smi", "/usr/local/Ascend/driver/tools/npu-smi"
) if Path(p).is_file()), None)
report["npu_smi_present"] = bool(exe)
if exe:
    try:
        result = subprocess.run([exe, "info"], capture_output=True, text=True, timeout=20)
        report["npu_smi_exit"] = result.returncode
        lines = []
        for line in result.stdout.splitlines():
            if "Process" in line or "进程" in line:
                break
            if line.startswith(("+", "|")):
                lines.append(line)
        report["device_summary"] = "\n".join(lines)[:5500]
    except subprocess.TimeoutExpired:
        report["npu_smi_status"] = "TIMEOUT"
report["urma_devices"] = sorted(glob.glob("/dev/uburma*"))[:16]
if shutil.which("docker"):
    try:
        result = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                                capture_output=True, text=True, timeout=8)
        report["containers"] = result.stdout.splitlines()[:8] if result.returncode == 0 else []
    except subprocess.TimeoutExpired:
        report["container_query"] = "TIMEOUT"
print(json.dumps(report, ensure_ascii=False))
