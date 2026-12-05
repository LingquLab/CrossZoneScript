#!/usr/bin/env bash
# Copyright (c) 2026 TileXR Project.
# 只读采集机器身份、构建工具、CANN/驱动版本入口、卡信息和指定目录的留存报告文件名。
set -u
printf 'IDENTITY\n'
hostname
id
uname -m
printf 'AUTHORIZED_DIRECTORY\n'
if [ -d /home/h30059441 ]; then
    ls -ld /home/h30059441
    df -h /home/h30059441
    test -w /home/h30059441 && printf 'directory_writable=yes\n'
else
    printf 'directory_exists=no\n'
fi
printf 'TOOL_PATHS\n'
for tool in git cmake g++ python3 mpirun bisheng npu-smi hccn_tool; do
    command -v "$tool" || true
done
printf 'CANN_ROOTS_AND_METADATA\n'
for root in /usr/local/Ascend /home/pkg; do
    if [ -d "$root" ]; then
        find "$root" -maxdepth 4 \( -name set_env.sh -o -name version.info -o -name ascend_toolkit_install.info -o -name alltoall_test \) -type f -print 2>/dev/null | head -n 35
    fi
done
for metadata in /usr/local/Ascend/driver/version.info /etc/ascend_install.info; do
    if [ -r "$metadata" ]; then
        printf 'VERSION_FILE %s\n' "$metadata"
        head -n 20 "$metadata"
    fi
done
printf 'NPU_RAW_STATUS\n'
if command -v npu-smi >/dev/null 2>&1; then
    timeout 15 npu-smi info 2>&1 | head -n 110
    printf 'NPU_INFO_STATUS=%s\n' "${PIPESTATUS[0]}"
else
    printf 'npu_smi_unavailable\n'
fi
printf 'NETWORK_INTERFACES\n'
ip -brief address 2>/dev/null | head -n 12
printf 'RETAINED_REPORT_FILENAMES\n'
if [ -d /home/h30059441 ]; then
    find /home/h30059441 -maxdepth 4 -type f \( -iname '*hccl*.log' -o -iname '*qualification*.json' -o -iname '*aiv*verification*' -o -iname '*daf*perf*.json' -o -name alltoall_test -o -name set_env.sh \) -print 2>/dev/null | head -n 45
fi
printf 'ASSESSMENT_ONLY_NO_REMOTE_WRITES_NO_NPU_TESTS\n'
