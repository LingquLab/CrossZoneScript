# Copyright (c) 2026 TileXR Project.
# 使用容器通信网卡验证MPI，并在独立目录编译系统配套HCCL Test。
from remote_preflight import ns,root
from pathlib import Path
import json,shlex,re
base='/cache/grouped-validation-d6ed91a6';evidence=root/'mpi-evidence'
def call(cmd,timeout=120,label='fix'):
 p=ns['cloud'](0,cmd,capture_output=True,timeout=timeout)
 (evidence/(label+'.out')).write_bytes(p.stdout);(evidence/(label+'.err')).write_bytes(p.stderr)
 return p
rows=[]
for nic in ['enp39s0f4v0']:
 mpi='mpirun --allow-run-as-root --prefix /usr/local/openmpi --mca plm_rsh_agent '+base+'/ssh_agent.sh --mca plm_rsh_no_tree_spawn 1 --mca routed direct --mca oob_tcp_if_include '+nic+' --mca btl_tcp_if_include '+nic+' --mca btl self,vader,tcp --bind-to none --map-by ppr:8:node --hostfile '+base+'/hostfile -n 32'
 p=call('timeout 40 '+mpi+' hostname',timeout=55,label='mpi-'+nic)
 names=re.findall(r'^hyperinstance-gc5jf-\d+$',p.stdout.decode(errors='replace'),re.M)
 rows.append({'nic':nic,'code':p.returncode,'hosts':{n:names.count(n) for n in sorted(set(names))},'stderr':p.stderr.decode(errors='replace')[-1800:]})
 if p.returncode==0 and len(names)==32:
  assert all(names.count('hyperinstance-gc5jf-%05d'%i)==8 for i in [1,5,8,6])
  (root/'mpi-command.txt').write_text(mpi)
  call('printf %s '+shlex.quote(mpi)+' > '+base+'/mpi-command.txt',label='save-mpi')
script=r'''set -e
base=/cache/grouped-validation-d6ed91a6
test ! -e "$base/hccl-test-source" && cp -a /usr/local/Ascend/cann-9.2.2/tools/hccl_test "$base/hccl-test-source"
cd "$base/hccl-test-source"
make MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/cann-9.2.2/aarch64-linux alltoall_test -j8 > "$base/hccl-build.log" 2>&1 || { tail -n 12 "$base/hccl-build.log"; exit 3; }
sha256sum bin/alltoall_test
timeout 15 bin/alltoall_test -h
'''
p=call('bash -c '+shlex.quote(script),timeout=240,label='hccl-build')
print(json.dumps({'mpi':rows,'hccl_build_code':p.returncode,'hccl_help':p.stdout.decode(errors='replace')[-7000:],'error':p.stderr.decode(errors='replace')[-1200:]}))
assert p.returncode==0 and (root/'mpi-command.txt').exists()
