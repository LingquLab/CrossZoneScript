from concurrent.futures import ThreadPoolExecutor
import json
from connection import inputs, connect, execute

ENV = r"""
export LC_ALL=C
base=/var/tmp/tilexr-t7-host-9e2917e9-0f0d98c0fb
for f in /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/cann-9.2.0/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do
   if test -r "$f"; then . "$f" >/dev/null 2>&1 || true; break; fi
done
for name in python3 gcc g++ make cmake mpirun ssh scp msprof bisheng; do
    p=$(command -v "$name") && printf 'T7 %s %s\n' "$name" "$p"
done
python3 -c 'import sys; print("T7 python_version",sys.version.split()[0])'
for p in /usr/lib64/openmpi/bin/mpirun /usr/local/openmpi*/bin/mpirun /opt/mpi*/bin/mpirun /opt/hpcx*/ompi/bin/mpirun /usr/local/mpi*/bin/mpirun /usr/local/python*/bin/python3; do
    test ! -x "$p" || printf 'T7 tool_path %s\n' "$p"
done
for p in /shared /mnt/shared /workspace /mnt/share /data /home/work; do
    if test -d "$p"; then echo "T7 fs $p $(stat -f -c %T "$p")"; fi
done
findmnt -rn -o FSTYPE,TARGET | awk '$1 ~ /nfs|lustre|beegfs|ceph|dpc|fuse|gpfs/{print "T7 mount",$1,$2}' | head -18
df -Pm /var/tmp | awk 'NR==2{print "T7 free_MiB",$4}'
if test -r /usr/local/Ascend/driver/version.info; then head -1 /usr/local/Ascend/driver/version.info | sed 's/^/T7 driver /'; fi
p=$(timeout 6 npu-smi info -t board -i 0 -c 0 2>/dev/null)
printf '%s\n' "$p" | grep -Ei 'Chip Name|Product Name|Chip Type|Board Name' | head -6 | sed 's/^/T7 chip /'
p=$(timeout 6 npu-smi info -t proc-mem -i 0 2>/dev/null)
printf '%s\n' "$p" | awk -F: 'tolower($1) ~ /process id/{n++; if (($2+0)>0) pos++} tolower($1) ~ /process memory/{mem+=$2+0} END{print "T7 npu0_process_lines",n+0,"positive_pids",pos+0,"memory",mem+0}'
if test -f "$base/build.log"; then
    printf 'T7 build_log_present\n'
    if test -x "$base/build/src/moonep/combine_ht/tilexr_combine_ht_test"; then printf 'T7 build_binary_present\n'; fi
fi
"""
args,nodes=inputs()
with connect(args) as jump:
    def inspect(node):
        return node, execute(jump,node,["bash","-s"],data=ENV.encode(),timeout=35)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=dict(pool.map(inspect,nodes))
    tests=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no","-o","ConnectTimeout=4",
           "root@"+nodes[1],"true"]
    try:
        execute(jump,nodes[0],tests,timeout=8)
        rows[nodes[0]].append("MPI launcher can SSH to second node")
    except RuntimeError:
        rows[nodes[0]].append("no verified SSH route from leader to second node")
print(json.dumps(rows,separators=(",",":")))
