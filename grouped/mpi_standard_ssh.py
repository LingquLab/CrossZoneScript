# Copyright (c) 2026 TileXR Project.
# 使用OpenMPI识别的原生SSH入口与专属端口配置，避免自定义启动器的命令转义差异。
from remote_preflight import ns,root
import shlex,json,re
base='/cache/grouped-validation-d6ed91a6';evidence=root/'mpi-evidence'
cfg=''.join('Host '+host+'\n  Port '+str(port)+'\n' for host,port in [('10.129.106.238',30087),('10.129.109.110',30088),('10.129.105.154',30094),('10.129.107.97',30095)])+'Host *\n  BatchMode yes\n  StrictHostKeyChecking accept-new\n'
def call(cmd,timeout=80,label='ssh'):
 p=ns['cloud'](0,cmd,capture_output=True,timeout=timeout)
 (evidence/(label+'.out')).write_bytes(p.stdout);(evidence/(label+'.err')).write_bytes(p.stderr);return p
p=call('printf %s '+shlex.quote(cfg)+' > '+base+'/ssh_config; chmod 600 '+base+'/ssh_config',label='ssh-config')
assert p.returncode==0
rows=[];success=False
for nic in ['enp39s0f4v0','enp39s0f3']:
 mpi='mpirun --allow-run-as-root --prefix /usr/local/openmpi --mca plm_rsh_agent ssh --mca plm_rsh_args '+shlex.quote('-F '+base+'/ssh_config')+' --mca plm_rsh_no_tree_spawn 1 --mca routed direct --mca oob_tcp_if_include '+nic+' --mca btl_tcp_if_include '+nic+' --mca btl self,vader,tcp --bind-to none --map-by ppr:8:node --hostfile '+base+'/hostfile -n 32'
 p=call('timeout 35 '+mpi+' hostname',timeout=50,label='native-'+nic)
 names=re.findall(r'^hyperinstance-gc5jf-\d+$',p.stdout.decode(errors='replace'),re.M)
 rows.append({'nic':nic,'code':p.returncode,'hosts':{n:names.count(n) for n in sorted(set(names))},'err':p.stderr.decode(errors='replace')[-2000:]})
 if p.returncode==0 and len(names)==32:
  assert all(names.count('hyperinstance-gc5jf-%05d'%i)==8 for i in [1,5,8,6])
  (root/'mpi-command.txt').write_text(mpi);call('printf %s '+shlex.quote(mpi)+' > '+base+'/mpi-command.txt',label='save-native')
  success=True;break
p=call('export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; timeout 15 '+base+'/hccl-test-source/bin/alltoall_test -h',timeout=25,label='hccl-help')
print(json.dumps({'mpi':rows,'help_code':p.returncode,'help':p.stdout.decode(errors='replace')[-8500:],'help_err':p.stderr.decode(errors='replace')[-800:]}))
assert success and p.returncode==0
