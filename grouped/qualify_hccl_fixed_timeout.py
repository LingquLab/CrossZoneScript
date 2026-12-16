# Copyright (c) 2026 TileXR Project.
# 在新四机执行唯一一次官方32P AI CPU AllToAll资格认证，保留每rank日志。
from pathlib import Path
from remote_preflight import ns,root
import json,base64,hashlib,shlex,concurrent.futures
base='/cache/grouped-validation-d6ed91a6';evidence=root/'qualification-evidence';evidence.mkdir(exist_ok=True)
def call(i,cmd,data=None,timeout=100,label='query',allow_failure=False):
 p=ns['cloud'](i,cmd,input=data,capture_output=True,timeout=timeout)
 (evidence/('%s-node%d.out'%(label,i))).write_bytes(p.stdout);(evidence/('%s-node%d.err'%(label,i))).write_bytes(p.stderr)
 if p.returncode and not allow_failure:raise RuntimeError(label+' node '+str(i)+' code '+str(p.returncode))
 return p
raw=call(0,'echo GCBEGIN; base64 -w0 '+base+'/hccl-test-source/bin/alltoall_test; echo; echo GCEND',label='official-fetch').stdout
binary=base64.b64decode(raw.split(b'GCBEGIN')[-1].split(b'GCEND')[0]);assert binary[:4]==b'\x7fELF'
sha=hashlib.sha256(binary).hexdigest()
runner="""#!/usr/bin/env bash
out=$1; lib=$2; shift 2
mkdir -p "$out"
rank=${OMPI_COMM_WORLD_RANK:?}
exec >> "$out/rank$rank.log" 2>&1
printf 'RUNNER rank=%s hostname=%s\\n' "$rank" "$(hostname)"
if test -f /usr/local/Ascend/ascend-toolkit/set_env.sh; then source /usr/local/Ascend/ascend-toolkit/set_env.sh; else source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; fi
export LD_LIBRARY_PATH="$lib:/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"
"$@"
code=$?
printf 'RUNNER_EXIT rank=%s code=%s\\n' "$rank" "$code"
exit "$code"
"""
def setup(i):
 out=call(i,'npu-smi info',label='occupancy').stdout.decode(errors='replace')
 assert out.count('No running processes found in NPU')==8,'NPU occupied'
 cmd='set -e; mkdir -p '+base+'/hccl-test-bin; cat > '+base+'/hccl-test-bin/alltoall_test; chmod 700 '+base+'/hccl-test-bin/alltoall_test; echo '+shlex.quote(sha+'  '+base+'/hccl-test-bin/alltoall_test')+' | sha256sum -c -; printf %s '+shlex.quote(runner)+' > '+base+'/rank_runner.sh; chmod 700 '+base+'/rank_runner.sh'
 call(i,cmd,binary,label='official-deploy')
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as p:list(p.map(setup,range(4)))
mpi=(root/'mpi-command.txt').read_text()
outdir=base+'/results/hccl-qualification-fixed-timeout'
env='-x HCCL_SOCKET_IFNAME=enp39s0f4v0 -x HCCL_OP_EXPANSION_MODE=AI_CPU -x HCCL_CONNECT_TIMEOUT=120 -x HCCL_EXEC_TIMEOUT=90 -x HCCL_WHITELIST_DISABLE=1'
command='timeout --signal=TERM --kill-after=15 210 '+mpi+' '+env+' '+base+'/rank_runner.sh '+outdir+' '+base+'/baseline/off-v2/install/lib '+base+'/hccl-test-bin/alltoall_test -a aicpu_ts -b 1G -e 1G -n 5 -w 2 -c 2 -p 8 -d int32'
(root/'qualification-command.txt').write_text(command)
p=call(0,command,timeout=235,label='official-run',allow_failure=True)
collect=r'''import json,re
from pathlib import Path
d=Path(DIR);rows=[]
for p in sorted(d.glob('rank*.log')):
 s=p.read_text(errors='replace')
 rows.append({'rank':int(re.search(r'rank(\d+)',p.name).group(1)),'bytes':len(s),'exit':re.findall(r'RUNNER_EXIT rank=\d+ code=(\d+)',s),'failure_lines':[x[:220] for x in s.splitlines() if re.search(r'failed|invalid data|data.*mismatch|\[ERROR\]|\[FAIL\]|timed? ?out',x,re.I)][-3:],'tail':s.splitlines()[-5:]})
print(json.dumps(rows))'''.replace('DIR',repr(outdir))
rows=[]
for i in range(4):
 q=call(i,'python3 -c '+shlex.quote(collect),label='official-summary')
 line=q.stdout.decode(errors='replace').splitlines()[-1];rows+=json.loads(line)
(evidence/'summary-fixed-timeout.json').write_text(json.dumps({'exit_code':p.returncode,'binary_sha256':sha,'rows':rows},indent=2))
print(json.dumps({'exit_code':p.returncode,'binary_sha256':sha,'output_directory':outdir,'ranks':rows}))
assert p.returncode==0 and len(rows)==32 and {r['rank'] for r in rows}==set(range(32))
assert all(r['exit']==['0'] and not r['failure_lines'] for r in rows)
