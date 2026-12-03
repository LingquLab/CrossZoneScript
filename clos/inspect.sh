#!/usr/bin/env bash
# 只读核实编号、进程占用、CANN 工具路径和访问链路接口，不启动 NPU 工作负载。
set -u
printf '\n=== NPU mapping ===\n'
timeout 12 npu-smi info -m 2>&1
printf 'mapping_exit=%s\n' "$?"
printf '\n=== detailed occupancy evidence ===\n'
for device in 7 11 14 15; do
    printf '\nDEVICE=%s\n' "$device"
    timeout 8 npu-smi info -t proc-mem -i "$device" 2>&1
    printf 'proc_mem_exit=%s\n' "$?"
done
printf '\n=== topology help and observation ===\n'
timeout 8 npu-smi info -t topo 2>&1 | head -65
printf '\n=== actual compiler and toolkit discovery ===\n'
find /usr/local/Ascend -maxdepth 5 \( -name set_env.sh -o -name bisheng -o -name libascendcl.so -o -name version.cfg \) -print 2>/dev/null | head -100
for root in /usr/local/Ascend/cann /usr/local/Ascend/cann/latest /usr/local/Ascend/ascend-toolkit/latest /usr/local/Ascend/cann-*; do
    if [ -f "$root/set_env.sh" ]; then
        printf '\nENV_SCRIPT=%s\n' "$root/set_env.sh"
        set +u
        source "$root/set_env.sh" >/dev/null 2>&1
        set -u
        printf 'ASCEND_HOME_PATH=%s\n' "${ASCEND_HOME_PATH:-}"
        printf 'ASCEND_OPP_PATH=%s\n' "${ASCEND_OPP_PATH:-}"
        command -v bisheng || true
        command -v cmake || true
        command -v g++ || true
        command -v python3 || true
        break
    fi
done
printf '\n=== IPC access-link declarations ===\n'
find /usr/local/Ascend -maxdepth 7 -path '*/acl/acl_rt.h' -type f -print 2>/dev/null | head -12 | while read -r header; do
    printf 'HEADER=%s\n' "$header"
    grep -nE 'aclrtIpcMemSetAttr|ACL_RT_IPC_MEM_ATTR_ACCESS_LINK|aclrtGetDevicePhyIdByIndex|aclrtGetDeviceIndexByPhyId' "$header" | head -20
done
printf '\n=== existing deployment and qualification record locations ===\n'
for root in /home/c00996840/ai/TileXR /opt/hccl_test /usr/local/Ascend; do
    if [ -d "$root" ]; then
        find "$root" -maxdepth 5 -type f \( -iname '*hccl*baseline*' -o -iname '*hccl*result*' -o -iname '*qualification*' -o -name 'all_reduce_test' -o -name 'reduce_test' \) -print 2>/dev/null | head -35
    fi
done
exit 0
