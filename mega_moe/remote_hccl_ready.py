#!/usr/bin/env python3
"""加载命令级 CANN/MPI 环境，检查官方 HCCL 二进制、参数及当前设备占用。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess


def probe(script, limit=7000):
    prefix = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || exit; '
              'export LD_LIBRARY_PATH="/home/anaconda3/lib:${LD_LIBRARY_PATH:-}"; ')
    try:
        result = subprocess.run(["bash", "-c", prefix + script], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=20)
        return {"exit": result.returncode, "output": result.stdout[:limit].decode("utf-8", "replace"),
                "truncated": len(result.stdout) > limit}
    except Exception as exc:
        return {"error_type": type(exc).__name__}


binary = Path("/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test")
report = {"binary": str(binary), "exists": binary.is_file()}
if binary.is_file():
    report["sha256"] = hashlib.sha256(binary.read_bytes()).hexdigest()
    report["loaded_dependencies"] = probe("ldd " + str(binary), 4500)
    report["hccl_help"] = probe(str(binary) + " -h", 9000)
report["hydra_help"] = probe("/home/anaconda3/bin/mpiexec -help", 7000)
report["device0_occupancy"] = probe("npu-smi info -t proc-mem -i 0", 1500)
report["urma_device_summary"] = probe("urma_admin show -b", 5500)
# 官方说明只返回启动相关的短片段，完整原文保留在目标机器。
readme = binary.parent.parent / "README.md"
if readme.is_file():
    lines = readme.read_text(errors="replace").splitlines()
    selected = [x[:300] for x in lines if re.search(
        r"aiv_only|MPI_ROOT|MPI_HOME|mpirun|mpiexec|rank_table|RANK_TABLE|HCCL_OP_BASE_FFTS_MODE|--np|--host", x)][:8]
    report["official_launch_hints"] = selected
report["qualification_test_executed"] = False
print(json.dumps(report, ensure_ascii=False))
