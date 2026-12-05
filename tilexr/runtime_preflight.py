# Copyright (c) 2026 TileXR Project.
# 读取两机实际工具链、已有基线文件与逐卡进程；此阶段不创建远端文件或运行 NPU 测试。
import json
import os
from pathlib import Path
import subprocess

worktree = Path("D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4")
remote = r'''set -u
printf 'IDENTITY_AND_TIME\n'
hostname
date -u +%FT%TZ
printf 'RESOLVED_TOOLS\n'
for name in bisheng npu-smi hccn_tool mpirun cmake python3; do
    path=$(command -v "$name" || true)
    printf '%s=%s\n' "$name" "$path"
    [ -z "$path" ] || readlink -f "$path"
done
printf 'CANN_ENVIRONMENT_ENTRIES\n'
for root in /home/pkg /usr/local/Ascend; do
    [ ! -d "$root" ] || timeout 15 find -L "$root" -maxdepth 5 -name set_env.sh -print 2>/dev/null | head -n 30
done
printf 'ACTIVE_CANN_SELECTION\n'
for variable in ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH ASCEND_CUSTOM_OPP_PATH; do
    printf '%s=%s\n' "$variable" "${!variable-}"
done
printf 'QUALIFICATION_AND_BENCHMARK_PATHS\n'
for root in /home /data /opt; do
    [ ! -d "$root" ] || timeout 15 find "$root" -maxdepth 6 -type f \( -name alltoall_test -o -name all_reduce_test -o -iname '*hccl*qualification*' -o -iname '*aiv*verification*' -o -iname '*hccl*4p*.log' -o -iname '*hccl*8p*.log' -o -iname '*hccl*16p*.log' -o -iname '*hccl_test*.log' \) -print 2>/dev/null | head -n 40
done
printf 'EXISTING_GIT_ROOTS\n'
for root in /home /data; do
    [ ! -d "$root" ] || timeout 10 find "$root" -maxdepth 4 -name .git -type d -print 2>/dev/null | head -n 10
done
printf 'COMMUNICATION_TOOL_USAGE\n'
timeout 5 hccn_tool --help 2>&1 | head -n 35
printf 'DEVICE_PROCESS_OCCUPANCY\n'
for device in 0 1 2 3 4 5 6 7; do
    printf 'DEVICE=%s\n' "$device"
    timeout 5 npu-smi info -t proc-mem -i "$device" 2>&1 | head -n 12
    printf 'PROBE_STATUS=%s\n' "${PIPESTATUS[0]}"
done
printf 'READONLY_PREFLIGHT_COMPLETE\n'
'''
command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(worktree / "tools/tssh/tssh.cmd"),
           "-C", "green-daf-assessment", "--connect-timeout", "8", "--timeout", "150", "-I", "--", "bash", "-s"]
result = subprocess.run(command, input=remote.encode(), capture_output=True, timeout=165)
print(json.dumps({"exit_code": result.returncode,
                  "output": result.stdout.decode("utf-8", errors="replace")[:40000],
                  "stderr": result.stderr.decode("utf-8", errors="replace")[:1000],
                  "scope": "remote read-only; no build, NPU launch, credential changes or writes"}))
raise SystemExit(0 if result.returncode == 0 else 3)
