# Copyright (c) 2026 TileXR Project.
# 编译独立同进程生命周期回归程序，严格检查32rank的每个周期及清理状态。
from remote_preflight import ns,root
from pathlib import Path
import argparse,json,shlex,base64,re,concurrent.futures,statistics,hashlib
parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True);args=json.loads(parser.parse_args().args_file.read_text())
base='/cache/grouped-validation-d6ed91a6';build=base+'/candidate-v3/off-v2';label=args.get('label','v3-lifecycle');cycles=int(args.get('cycles',20));assert re.fullmatch('[a-zA-Z0-9_.-]+',label)
evidence=root/'lifecycle-evidence'/label;evidence.mkdir(parents=True,exist_ok=True)
def call(i,cmd,data=None,timeout=120,stage='query'):
 p=ns['cloud'](i,cmd,input=data,capture_output=True,timeout=timeout)
 (evidence/(stage+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(stage+'-node'+str(i)+'.err')).write_bytes(p.stderr);return p
src=(Path(__file__).parent/'lifecycle.cpp').read_bytes();p=call(0,'cat > '+base+'/scripts/lifecycle.cpp',src,stage='source');assert p.returncode==0
cmd='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; mpicxx -O3 -std=c++17 '+base+'/scripts/lifecycle.cpp -I'+build+'/install/include -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/include -L'+build+'/install/lib -L/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+base+'/lifecycle'
p=call(0,cmd,stage='compile');assert p.returncode==0,p.stderr.decode(errors='replace')[-1000:]
raw=call(0,'echo LBEGIN; base64 -w0 '+base+'/lifecycle; echo; echo LEND',stage='fetch').stdout
binary=base64.b64decode(raw.split(b'LBEGIN')[-1].split(b'LEND')[0]);assert binary[:4]==b'\x7fELF'
for i in [1,2,3]:
 p=call(i,'cat > '+base+'/lifecycle; chmod 700 '+base+'/lifecycle',binary,stage='deploy');assert p.returncode==0
outdir=base+'/results/'+label
for i in range(4):
 p=call(i,'set -e; test ! -e '+outdir+'; mkdir -p '+outdir,stage='prepare');assert p.returncode==0
mpi=(root/'mpi-command.txt').read_text()
env={'HCCL_SOCKET_IFNAME':'enp39s0f4v0','HCCL_CONNECT_TIMEOUT':'120','HCCL_OP_EXPANSION_MODE':'AI_CPU','HCCL_EXEC_TIMEOUT':'120','HCCL_WHITELIST_DISABLE':'1','TILEXR_COMM_ID':'10.255.4.84:29800','TILEXR_ENABLE_CREDIT_IPC':'1','TILEXR_ENABLE_SDMA':'1','TILEXR_UDMA_SHARED_QP_COUNT':'39','TILEXR_A5_NO_CREDIT':'1','TILEXR_A5_OVERLAP_COPY':str(args.get('overlap_copy',1)),'TILEXR_A5_INTERLEAVE':str(args.get('interleave',1)),'TILEXR_A5_PRIMARY_1024':str(args.get('primary_1024',768))}
command='timeout --signal=TERM --kill-after=15 '+str(args.get('timeout',1000))+' '+mpi+' '+' '.join('-x '+shlex.quote(k+'='+v) for k,v in env.items())+' '+base+'/rank_runner.sh '+outdir+' '+build+'/install/lib '+base+'/lifecycle '+str(cycles)+' '+str(args.get('bytes',1048576))
(evidence/'command.txt').write_text(command);p=call(0,command,timeout=args.get('timeout',1000)+30,stage='run')
alltext=''
for i in range(4):
 code="from pathlib import Path;import json;print(json.dumps([{'name':p.name,'text':p.read_text(errors='replace')} for p in Path("+repr(outdir)+").glob('rank*.log')]))"
 q=call(i,'python3 -c '+shlex.quote(code),stage='collect');assert q.returncode==0
 rows=json.loads(q.stdout.decode(errors='replace').splitlines()[-1])
 for row in rows:(evidence/row['name']).write_text(row['text']);alltext+='\n'+row['text']
passes=re.findall(r'PASS rank=(\d+) mode=lifecycle cycles=(\d+)',alltext)
values=re.findall(r'LIFECYCLE rank=(\d+) cycle=(\d+) bytes=(\d+) errors=0 init_us=([\d.e+\-]+) destroy_us=([\d.e+\-]+)',alltext)
failures=[l[:300] for l in alltext.splitlines() if re.search(r'FAIL |MISMATCH|failed|cleanup incomplete|unimport failed|double.free|invalid pointer',l,re.I)]
result={'label':label,'returncode':p.returncode,'cycles':cycles,'ranks':len(passes),'validated_rank_cycles':len(values),'binary_sha256':hashlib.sha256(binary).hexdigest(),'output_directory':outdir,'configuration':env,'failure_excerpt':failures[:8]}
valid=p.returncode==0 and len(passes)==32 and {(int(r),int(c)) for r,c,b,t,d in values}=={(r,c) for r in range(32) for c in range(cycles)} and len(values)==32*cycles and not failures
if valid:
 result['max_rank_init_us_per_cycle']=[max(float(t) for r,c,b,t,d in values if int(c)==i) for i in range(cycles)]
 result['max_rank_destroy_us_per_cycle']=[max(float(d) for r,c,b,t,d in values if int(c)==i) for i in range(cycles)]
result['status']='PASS' if valid else 'FAIL';(evidence/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if not valid:raise SystemExit(2)
