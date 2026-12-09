#!/usr/bin/env bash
# 功能：为本任务的 MPI、正确性与性能进程设置一致的包、CANN 和通信路径。
set -eo pipefail
export PATH="/usr/local/python3.12.13/bin:/usr/local/mpich-4.1.3/bin:${PATH:-/usr/local/bin:/usr/bin:/bin}"
source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || \
  source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
set -u
source /work/runtime/node_env.sh
torch_libraries=$(python3 -c 'import importlib.util,pathlib; print(":".join(str(pathlib.Path(importlib.util.find_spec(name).origin).parent/"lib") for name in ("torch","torch_npu")))')
export LD_LIBRARY_PATH="/work/output/compiler-runtime:/usr/local/mpich-4.1.3/lib:${torch_libraries}:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="/work/output/python${PYTHONPATH:+:$PYTHONPATH}"
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export TILEXR_UDMA_ROOTINFO_PATH=/work/runtime/rootinfo.json
export DG_JIT_CACHE_DIR=/work/output/jit-cache
export ASCEND_LAUNCH_BLOCKING=0
export HCCL_CONNECT_TIMEOUT=300 HCCL_EXEC_TIMEOUT=300 HCCL_SOCKET_FAMILY=AF_INET
export ASCEND_GLOBAL_LOG_LEVEL=3 OMP_NUM_THREADS=1 PYTHONUNBUFFERED=1
exec "$@"
