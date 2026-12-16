# Copyright (c) 2026 TileXR Project.
# 配置本作业专属MPI端口映射并编译系统附带的官方HCCL Test，不执行NPU算子。
from pathlib import Path
import json,shlex,re
from remote_preflight import ns,root
remote_root='/cache/grouped-validation-d6ed91a6';evidence=root/'mpi-evidence';evidence.mkdir(exist_ok=True)
def call(cmd,timeout=120,label='setup'):
 p=ns['cloud'](0,cmd,capture_output=True,timeout=timeout)
 (evidence/(label+'.out')).write_bytes(p.stdout);(evidence/(label+'.err')).write_bytes(p.stderr)
 if p.returncode:raise RuntimeError(label+' failed code '+str(p.returncode))
 return p.stdout.decode(errors='replace')
agent="""#!/usr/bin/env bash
set -e
host=$1; shift
plain=${host#*@}
case "$plain" in
10.129.106.238) port=30087;;
10.129.109.110) port=30088;;
10.129.105.154) port=30094;;
10.129.107.97) port=30095;;
*) exit 47;;
esac
exec /usr/bin/ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -p "$port" "$host" "$@"
"""
hostfile=''.join(host+' slots=8\n' for host in ['10.129.106.238','10.129.109.110','10.129.105.154','10.129.107.97'])
command='set -e; printf %s '+shlex.quote(agent)+' > '+remote_root+'/ssh_agent.sh; chmod 700 '+remote_root+'/ssh_agent.sh; printf %s '+shlex.quote(hostfile)+' > '+remote_root+'/hostfile'
call(command)
mpi='mpirun --allow-run-as-root --prefix /usr/local/openmpi --mca plm_rsh_agent '+remote_root+'/ssh_agent.sh --mca plm_rsh_no_tree_spawn 1 --mca oob_tcp_if_include enp39s0f3 --mca btl_tcp_if_include enp39s0f3 --mca btl self,vader,tcp --bind-to none --map-by ppr:8:node --hostfile '+remote_root+'/hostfile -n 32'
out=call('timeout 60 '+mpi+' hostname',timeout=75,label='mpi32')
names=re.findall(r'^hyperinstance-gc5jf-\d+$',out,re.M)
assert len(names)==32 and all(names.count('hyperinstance-gc5jf-%05d'%i)==8 for i in [1,5,8,6]),names
find=r'''set -e
for d in /usr/local/Ascend/{cann-9.2.2,ascend-toolkit/latest}/{tools/hccl_test,tools/hccl_test/hccl_test}; do
 if test -f "$d/Makefile"; then
  echo "GC_HCCL_SOURCE=$d"
  grep -E '^(ASCEND_DIR|MPI_HOME|HCCL|alltoall|CXX|INC|LIB|Common)' "$d/Makefile" | head -8
  echo GC_FILES
  find "$d" -maxdepth 2 -type f -name '*alltoall*' -o -name '*main*'
  exit 0
 fi
done
exit 3
'''
out=call(find,label='hccl-source')
print(json.dumps({'mpi32_host_counts':{n:names.count(n) for n in sorted(set(names))},'mpi_prefix':mpi,'hccl_source':out[-4500:]}))
