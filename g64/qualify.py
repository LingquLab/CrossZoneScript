# Copyright (c) 2026 TileXR Project.
# 先搜索本作业已有资格记录；仅无记录且64卡空闲时执行一次官方HCCL资格验证。
from connection import *
import json,shlex,re,concurrent.futures,base64,hashlib
qdir=evidence/'qualification';qdir.mkdir(exist_ok=True)
def call(i,cmd,data=None,timeout=120,label='query'):
 p=cloud(i,cmd,data,timeout);(qdir/(label+'-'+str(i)+'.out')).write_bytes(p.stdout);(qdir/(label+'-'+str(i)+'.err')).write_bytes(p.stderr);return p
assert not (evidence/'qualification.json').exists(),'reuse completed qualification; do not repeat'
# 新作业/cache预检为空；共享卷只检查本作业专属证据，不以其他作业或其他拓扑记录代替。
p=call(0,'test ! -e '+base+'/results/hccl-qualification; test ! -e /mnt/sfsturbo/grouped64-d6ed91a6-45a9b077/qualification.json',label='prior-record');assert p.returncode==0,'qualification evidence already exists'
for i in range(8):
 p=call(i,'npu-smi info',label='occupancy');assert p.returncode==0 and p.stdout.decode(errors='replace').count('No running processes found in NPU')==8,'NPU occupied'
cmd='set -e; cp -a /usr/local/Ascend/cann-9.2.2/tools/hccl_test '+base+'/hccl-test; cd '+base+'/hccl-test; export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; make -j8 MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/cann-9.2.2/aarch64-linux alltoall_test > '+base+'/hccl-test-build.log 2>&1'
p=call(0,cmd,timeout=300,label='build');assert p.returncode==0,'official build failed'
p=call(0,'echo BINBEGIN; base64 -w0 '+base+'/hccl-test/bin/alltoall_test; echo; echo BINEND',label='binary');assert p.returncode==0
binary=base64.b64decode(p.stdout.split(b'BINBEGIN')[-1].split(b'BINEND')[0]);sha=hashlib.sha256(binary).hexdigest()
for i in range(8):
 p=call(i,'cat > '+base+'/hccl-alltoall; chmod 700 '+base+'/hccl-alltoall',binary,label='deploy');assert p.returncode==0
mpi=(evidence/'mpi-command.txt').read_text();outdir=base+'/results/hccl-qualification'
command='timeout --signal=TERM --kill-after=15 300 '+mpi+' -x HCCL_SOCKET_IFNAME=eth0 -x HCCL_OP_EXPANSION_MODE=AI_CPU -x HCCL_CONNECT_TIMEOUT=120 -x HCCL_WHITELIST_DISABLE=1 '+base+'/rank_runner.sh '+outdir+' '+base+'/c192/off/install/lib '+base+'/hccl-alltoall -a aicpu_ts -b 1G -e 1G -n 5 -w 2 -c 2 -p 8 -d int32'
(qdir/'command.txt').write_text(command);p=call(0,command,timeout=330,label='run');rows=[]
for i in range(8):
 code="from pathlib import Path;import json;print(json.dumps([{'name':p.name,'text':p.read_text(errors='replace')} for p in Path("+repr(outdir)+").glob('rank*.log')]))"
 q=call(i,'python3 -c '+shlex.quote(code),label='logs');assert q.returncode==0
 for r in json.loads(q.stdout.decode(errors='replace').splitlines()[-1]):
  (qdir/r['name']).write_text(r['text']);text=r['text'];rows.append({'rank':int(re.search(r'rank(\d+)',r['name']).group(1)),'exit':re.findall(r'RUNNER_EXIT rank=\d+ code=(\d+)',text),'failure_lines':[l[:250] for l in text.splitlines() if re.search(r'failed|invalid data|mismatch|\[ERROR\]',l,re.I)],'tail':text.splitlines()[-5:]})
result={'exit_code':p.returncode,'binary_sha256':sha,'rows':rows};(evidence/'qualification.json').write_text(json.dumps(result,indent=2));print(json.dumps({'exit_code':p.returncode,'binary_sha256':sha,'ranks':len(rows),'rank0':[r for r in rows if r['rank']==0],'failures':[r for r in rows if r['exit']!=['0'] or r['failure_lines']]}))
assert p.returncode==0 and len(rows)==64 and {r['rank'] for r in rows}==set(range(64)) and all(r['exit']==['0'] and not r['failure_lines'] for r in rows)
assert any('success' in line and '1073741824' in line for r in rows if r['rank']==0 for line in r['tail'])
