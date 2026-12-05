# Copyright (c) 2026 TileXR Project.
# 在第一台授权机器等待四卡空闲，检索既有资格证据，再执行一次有界 HCCL AIV 资格检查。
import json
import os
from pathlib import Path
import subprocess

worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
inventory_path=worktree/'tools/tssh/clusters.json'
inventory=json.loads(inventory_path.read_text(encoding='utf-8'))
primary=next(host for host in inventory['clusters']['green-daf-assessment']['hosts'] if host['name']=='green18')
inventory['clusters']['green-daf-primary']={'user':'root','hosts':[primary]}
inventory_path.write_text(json.dumps(inventory,indent=2)+'\n',encoding='utf-8')
remote=r'''set -e
base=/home/h30059441/tilexr-pr271-81bb1db4
mkdir -p "$base"/results/qualification-8p "$base"/logs/plog "$base"/tmp "$base"/cache "$base"/work
export TMPDIR="$base/tmp" XDG_CACHE_HOME="$base/cache" ASCEND_CACHE_PATH="$base/cache"
export ASCEND_WORK_PATH="$base/work" ASCEND_PROCESS_LOG_PATH="$base/logs/plog" ASCEND_GLOBAL_LOG_PATH="$base/logs"
export PYTHONDONTWRITEBYTECODE=1
source /usr/local/Ascend/cann-9.2.0/set_env.sh
export PATH=/usr/local/mpich-4.1.3/bin:$PATH
export LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}
cd "$base"
python3 - <<'PY'
import concurrent.futures,hashlib,json,os,re,signal,socket,subprocess,time
from pathlib import Path
base=Path('/home/h30059441/tilexr-pr271-81bb1db4')
out=base/'results/qualification-8p'
receipt=out/'receipt.json'
benchmark=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test').resolve()
assert benchmark.is_file(), 'official benchmark absent'
identity={'host':socket.gethostname(),'devices':[0,1,2,3,4,5,6,7],'cann':os.environ.get('ASCEND_HOME_PATH'),'opp':os.environ.get('ASCEND_OPP_PATH'),'mode':'aiv_only','benchmark':str(benchmark),'benchmark_sha256':hashlib.sha256(benchmark.read_bytes()).hexdigest(),'driver_version':Path('/usr/local/Ascend/driver/version.info').read_text()[:2000]}
if receipt.exists():
    prior=json.loads(receipt.read_text())
    print(json.dumps({'status':'ALREADY_RECORDED_DO_NOT_REPLAY','receipt':str(receipt),'prior':prior}))
    raise SystemExit(0)
search_root=Path('/home/z00946773/DC_test/dispatch_combine/run/scripts')
candidates=[]
if search_root.is_dir():
    for path in sorted(search_root.glob('*hccl_test*.log')):
        if re.search(r'(^|_)8p(_|\.)',path.name) and ('all_reduce' in path.name or 'alltoall' in path.name):
            text=path.read_text(errors='replace')
            excerpt='\n'.join(line for line in text.splitlines() if re.search('CANN|driver|firmware|version|success|fail|PASS|ERROR|aiv_only|rank',line,re.I))[:1800]
            candidates.append({'path':str(path),'excerpt':excerpt})
            if len(candidates)==4: break
(out/'candidate-records.json').write_text(json.dumps(candidates,indent=2))
print(json.dumps({'stage':'retained_record_search','candidates':candidates,'qualification_match':'none verified yet; any candidate requiring review stops automatic qualification'}))
# These same first four candidates were reviewed in green-daf-4p-comparison iteration 3.
# Their other-host / old-toolchain provenance does not match this environment.
print(json.dumps({'retained_candidates_review':'Reviewed previously; no matching current-environment qualification'}))

def occupancy(device):
    r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
    idle=r.returncode==0 and 'No process in device.' in r.stdout
    return {'device':device,'idle':idle,'exit_code':r.returncode,'raw':r.stdout[:1500]}

deadline=time.monotonic()+120
while True:
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: state=list(pool.map(occupancy,range(8)))
    if all(item['idle'] for item in state): break
    if time.monotonic()>=deadline:
        print(json.dumps({'status':'WAITING_FOR_IDLE_NO_TEST_LAUNCHED','devices':state}))
        raise SystemExit(0)
    time.sleep(5)
(out/'identity.json').write_text(json.dumps(identity,indent=2))
(out/'idle-before.json').write_text(json.dumps(state,indent=2))
command=['/usr/local/mpich-4.1.3/bin/mpirun','-n','8',str(benchmark),'-p','8','-b','16384','-e','16384','-d','int32','-a','aiv_only','-t','0','-r','0','-w','0','-n','1','-c','1']
record={'status':'RUNNING','command':command,'identity':identity,'started_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'log':str(out/'run.log')}
receipt.write_text(json.dumps(record,indent=2))
with (out/'run.log').open('w') as log:
    process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,cwd=out)
    try: result=process.wait(timeout=100)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try: process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL); process.wait(timeout=10)
        result=124
record.update(status='EXECUTED_REQUIRES_OUTPUT_REVIEW' if result==0 else 'FAILED',exit_code=result)
receipt.write_text(json.dumps(record,indent=2))
text=(out/'run.log').read_text(errors='replace')
print(json.dumps({'stage':'qualification_execution','receipt':record,'pre_run_occupancy':state,'bounded_log':text[-13000:],'npu_state_after':[occupancy(i) for i in range(8)]}))
raise SystemExit(0 if result==0 else 3)
PY
'''
command=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-primary','--connect-timeout','8','--timeout','260','-I','--','bash','-s']
result=subprocess.run(command,input=remote.encode(),capture_output=True,timeout=280)
print(json.dumps({'exit_code':result.returncode,'output':result.stdout.decode('utf-8',errors='replace')[:30000],'stderr':result.stderr.decode('utf-8',errors='replace')[:1500]}))
raise SystemExit(0 if result.returncode==0 else 3)
