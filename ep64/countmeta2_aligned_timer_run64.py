import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
previous=json.loads((Path.cwd()/'countmeta2-correctness01/result.json').read_text())
assert previous['status']=='PASS' and previous['revision']==REV
assert len(previous['hosts'])==8 and all(r['correctness']=='PASS' and r['trace_validation']=='PASS' for h in previous['hosts'] for r in h['ranks'])
EXT=json.loads((Path.cwd()/'countmeta2-build'/'result.json').read_text())['extension_sha256']
RUN='/dev/shm/codex-megamoe-ep64-countmeta2-bs256-alignedtimer01'
ROOT=Path.cwd()/'countmeta2-alignedtimer01';ROOT.mkdir(exist_ok=True)
assert not (ROOT/'launch.json').exists(),'Prior launch exists, inspect before resuming'
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
HOSTS=['ep64-'+str(n) for n in range(57,65)]
def runtime(n):return '/dev/shm/codex-megamoe-ep64-countmeta2-bs256-20261215'
def command(alias,cmd):return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15',alias,cmd]
def remote(n,code,label,timeout=60,payload=None):
 code='\n'.join(k+'='+repr(v) for k,v in dict(REV=REV,EXT=EXT,RUN=RUN,RUNTIME=runtime(n),NODE=n-57).items())+'\n'+code
 p=subprocess.run(command('ep64-'+str(n),'docker exec '+('-i ' if payload else '')+'deepep_test python3 -c '+shlex.quote(code)),input=payload,capture_output=True,timeout=timeout)
 (ROOT/(str(n)+'-'+label+'.stdout')).write_bytes(p.stdout);(ROOT/(str(n)+'-'+label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed remote '+str(n)+' '+label
 return json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1])
RUNNER='#!/bin/bash\nset -euo pipefail\nr=RUNTIME_ROOT\nexport MEGAMOE_RUN_ROOT=/dev/shm/codex-megamoe-ep64-countmeta2-bs256-alignedtimer01\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport ASCEND_TOOLKIT_HOME="$ASCEND_HOME_PATH" ASCEND_OPP_PATH="$ASCEND_HOME_PATH/opp" ASCEND_AICPU_PATH="$ASCEND_HOME_PATH"\nexport PATH="$ASCEND_HOME_PATH/tools/ccec_compiler/bin:$ASCEND_HOME_PATH/bin:/usr/local/python3.12.13/bin:$PATH"\nexport LD_LIBRARY_PATH="$r/runtime/compiler-runtime:$ASCEND_HOME_PATH/lib64:${LD_LIBRARY_PATH:-}"\nexport PYTHONPATH="$r/runtime/source:$r/runtime/source/tests:${PYTHONPATH:-}"\nexport HCCL_SOCKET_IFNAME=bond0.700 GLOO_SOCKET_IFNAME=bond0.700\nexport HCCL_HOST_SOCKET_PORT_RANGE=auto HCCL_NPU_SOCKET_PORT_RANGE=auto\nexport HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=180\nexport ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7\nexport TMPDIR="$MEGAMOE_RUN_ROOT/tmp" DG_JIT_CACHE_DIR="$MEGAMOE_RUN_ROOT/jit"\nexport ASCEND_PROCESS_LOG_PATH="$MEGAMOE_RUN_ROOT/device-logs" ASCEND_WORK_PATH="$MEGAMOE_RUN_ROOT/device-work"\nexport OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TASK_QUEUE_ENABLE=0\nexport ASCEND_GLOBAL_LOG_LEVEL=3 CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts DG_JIT_LAUNCH_TIMEOUT=180\nmkdir -p "$TMPDIR" "$DG_JIT_CACHE_DIR" "$ASCEND_PROCESS_LOG_PATH" "$ASCEND_WORK_PATH"\ncd "$MEGAMOE_RUN_ROOT"\ntest ! -e started.json\nprintf \'{"node_rank":%s}\n\' "$1" > started.json\nset +e\ntimeout --kill-after=20s 1800s /usr/local/python3.12.13/bin/python3 "$MEGAMOE_RUN_ROOT/signal_origin_torchrun.py" --nnodes=8 --nproc-per-node=8 --node-rank="$1" --master-addr=7.248.102.57 --master-port=49866 --log-dir="$MEGAMOE_RUN_ROOT/torchrun-logs" --redirects=3 --tee=0 "$MEGAMOE_RUN_ROOT/benchmark.py"\nrc=$?\nprintf \'{"exit_code":%s}\n\' "$rc" > node-result.json\nexit "$rc"\n'
PROBE="\nimport concurrent.futures,json,re,subprocess\ndef one(d):\n try:\n  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=8)\n  valid=p.returncode==0 and re.search(r'NPU ID\\s*:\\s*'+str(d)+r'\\b',p.stdout) is not None\n  count=len(re.findall(r'Process id\\s*:',p.stdout))\n  state='busy' if valid and count else ('idle' if valid and 'No process in device.' in p.stdout else 'unknown')\n  return dict(device=d,state=state,process_count=count if valid else None)\n except (OSError,subprocess.TimeoutExpired):return dict(device=d,state='unknown')\nwith concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))\nhealth=[]\nfor d in range(8):\n try:\n  p=subprocess.run(['npu-smi','info','-t','health','-i',str(d)],capture_output=True,text=True,timeout=8)\n  health.append(dict(device=d,exit=p.returncode,health_lines=[x.strip() for x in p.stdout.splitlines() if any(k in x for k in ('Health Status','Error Code','Error Information'))]))\n except (OSError,subprocess.TimeoutExpired):health.append(dict(device=d,exit=None))\nprint(json.dumps(dict(devices=devices,all_idle=all(x['state']=='idle' for x in devices),health=health)))\n"

SETUP=r"""
import hashlib,json,shutil,sys
from pathlib import Path
r=Path(RUNTIME);ready=json.loads((r/'runtime-ready.json').read_text());assert ready['revision']==REV and ready['extension_sha256']==EXT
manifest=json.loads((r/'runtime/manifest.json').read_text())
for name,sha in manifest['files'].items():assert hashlib.sha256((r/'runtime'/name).read_bytes()).hexdigest()==sha
run=Path(RUN);assert not run.exists(),'Run directory already exists, inspect before retry'
assert shutil.disk_usage(run.parent).free>8*1024**3
run.mkdir();payload=json.load(sys.stdin)
for name,body in payload.items():(run/name).write_text(body)
signal_library=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-notimer03/libsignal_origin.so');assert signal_library.is_file(),'Signal logger unavailable'
shutil.copy2(signal_library,run/'libsignal_origin.so')
print(json.dumps(dict(prepared=True,revision=REV,runtime=RUNTIME,run=RUN,benchmark_sha256=hashlib.sha256((run/'benchmark.py').read_bytes()).hexdigest())))
"""
bench=Path(__file__).with_name('countmeta2_aligned_timer_worker.py').read_text()
def setup(n):
 runner=RUNNER.replace('r=RUNTIME_ROOT','r='+shlex.quote(runtime(n))).replace('export MEGAMOE_RUN_ROOT=', 'export MEGAMOE_RUNTIME_ROOT="$r"\nexport MEGAMOE_RUN_ROOT=')
 return dict(alias='ep64-'+str(n),**remote(n,SETUP,'setup',payload=json.dumps({'benchmark.py':bench,'run-node.sh':runner,'signal_origin_torchrun.py':Path(__file__).with_name('signal_origin_torchrun.py').read_text()}).encode()))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:prepared=list(pool.map(setup,range(57,65)))
(ROOT/'prepared.json').write_text(json.dumps(prepared,indent=2))
for attempt in range(61):
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:occupancy=list(pool.map(lambda n:dict(alias='ep64-'+str(n),**remote(n,PROBE,'occupancy-'+str(attempt))),range(57,65)))
 (ROOT/('occupancy-'+str(attempt)+'.json')).write_text(json.dumps(occupancy,indent=2))
 if all(row['all_idle'] for row in occupancy):break
 if attempt==60:raise RuntimeError('No workload started after one hour of occupancy checks')
 time.sleep(60)
with (ROOT/'launch.json').open('x') as out:json.dump(dict(revision=REV,occupancy=occupancy,prepared=prepared),out)
processes=[]
for n in range(57,65):
 log=(ROOT/(str(n)+'-launch.log')).open('wb')
 p=subprocess.Popen(command('ep64-'+str(n),'docker exec deepep_test bash '+RUN+'/run-node.sh '+str(n-57)),stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
 processes.append((n,p,log))
deadline=time.monotonic()+1860
while any(p.poll() is None for _,p,_ in processes):
 assert time.monotonic()<deadline,'Launcher deadline exceeded, inspect remote status before retry'
 time.sleep(2)
exits=[dict(alias='ep64-'+str(n),exit=p.returncode) for n,p,_ in processes]
for _,_,log in processes:log.close()
(ROOT/'exits.json').write_text(json.dumps(exits,indent=2))
CHECK="\nimport json\nfrom pathlib import Path\nr=Path(RUN);p=r/'node-result.json'\nranks=[]\nfor rank in range(NODE*8,(NODE+1)*8):\n d=r/'results'/f'rank{rank:04d}';c=d/'correctness.json'\n ranks.append(dict(rank=rank,correctness=json.loads(c.read_text()).get('status') if c.exists() else None,metadata=(d/'metadata.json').exists(),trace_validation=json.loads((d/'trace-validation.json').read_text()).get('status') if (d/'trace-validation.json').exists() else None))\nerrors=[]\nfor p in (r/'torchrun-logs').rglob('stderr.log'):\n for line in p.read_text(errors='replace').splitlines():\n  if any(x in line for x in ('Error:', 'AssertionError','RuntimeError','Timeout')) and len(errors)<5:errors.append(line[:700])\nsignals=[json.loads(x) for x in (r/'signal-origin.jsonl').read_text().splitlines()] if (r/'signal-origin.jsonl').exists() else []\nprint(json.dumps(dict(signal_origin=signals,node_result=json.loads((r/'node-result.json').read_text()) if (r/'node-result.json').exists() else None,ranks=ranks,errors=errors)))\n"
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda n:dict(alias='ep64-'+str(n),**remote(n,CHECK,'results')),range(57,65)))
report=dict(scope='Three isolated timer-on captures, each released by ClockAlign immediately before the fused kernel; timer readback/export after all captures. Not a continuous-window performance measurement.',status='PASS' if all(x['exit']==0 for x in exits) else 'FAIL',revision=REV,exits=exits,hosts=results,npu_workload_started=True)
(ROOT/'result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
assert all(z['correctness']=='PASS' and z['trace_validation']=='PASS' for h in results for z in h['ranks']), 'Missing correctness or trace validation receipts'
assert report['status']=='PASS','64P run failed; inspect retained evidence before any retry'
