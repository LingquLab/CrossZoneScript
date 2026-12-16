# Copyright (c) 2026 TileXR Project.
# 在四节点各启动一个hostname进程，保存MPI详细状态并定位官方HCCL工具源码。
from remote_preflight import ns,root
from pathlib import Path
import json,shlex
base='/cache/grouped-validation-d6ed91a6'
script=r'''set +e
base=/cache/grouped-validation-d6ed91a6
ps -eo pid,ppid,comm | grep -E 'orted|mpirun' > "$base/mpi-before.txt"
cp "$base/ssh_agent.sh" "$base/ssh_agent_debug.sh"
sed -i '3i printf "%q " "$@" >> /cache/grouped-validation-d6ed91a6/mpi-agent-args.log; echo >> /cache/grouped-validation-d6ed91a6/mpi-agent-args.log' "$base/ssh_agent_debug.sh"
chmod 700 "$base/ssh_agent_debug.sh"
timeout 30 mpirun --allow-run-as-root --prefix /usr/local/openmpi --mca plm_base_verbose 30 --mca oob_base_verbose 10 --mca plm_rsh_agent "$base/ssh_agent_debug.sh" --mca plm_rsh_no_tree_spawn 1 --mca oob_tcp_if_include enp39s0f3 --mca btl_tcp_if_include enp39s0f3 --mca btl self,vader,tcp --bind-to none --map-by ppr:1:node --hostfile "$base/hostfile" -n 4 hostname > "$base/mpi-debug.out" 2> "$base/mpi-debug.err"
code=$?
echo GC_MPI_CODE=$code
echo GC_AGENT_ARGS
cat "$base/mpi-agent-args.log" 2>/dev/null
echo GC_MPI_TAIL
tail -n 40 "$base/mpi-debug.err"
tail -n 8 "$base/mpi-debug.out"
echo GC_PROCESSES
cat "$base/mpi-before.txt"
ps -eo pid,ppid,comm | grep -E 'orted|mpirun'
echo GC_HCCL_SOURCES
for d in /usr/local/Ascend/{cann-9.2.2,ascend-toolkit/latest}/{tools/hccl_test,tools/hccl_test/hccl_test}; do
 if test -f "$d/Makefile"; then echo "$d"; grep -E '^(ASCEND_DIR|MPI_HOME|HCCL|alltoall|CXX|INC|LIB|Common)' "$d/Makefile" | head -8; fi
done
find /usr/local/Ascend/cann-9.2.2 -maxdepth 6 -name '*hccl*test*' 2>/dev/null | head -10
true
'''
p=ns['cloud'](0,'bash -c '+shlex.quote(script),capture_output=True,timeout=70)
d=root/'mpi-evidence';(d/'diagnose.out').write_bytes(p.stdout);(d/'diagnose.err').write_bytes(p.stderr)
print(json.dumps({'code':p.returncode,'out':p.stdout.decode(errors='replace')[-14000:],'error':p.stderr.decode(errors='replace')[-1200:]}))
assert p.returncode==0
