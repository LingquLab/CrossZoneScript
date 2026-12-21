# Copyright (c) 2026 TileXR Project.
# 在已确认空闲的新主机保存旧失败证据，并构建运行官方 8P AllGather；不停止已有进程。
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys

args=json.loads(sys.argv[1])
assert args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
assert platform.node()=='hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
root=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')

def emit(**fields):
    print(json.dumps(dict(task='urma8p',**fields)),flush=True)

if args['action'] in ('snapshot_old_failure','snapshot_current_ports'):
    if args['action']=='snapshot_old_failure':
        directory=root/'ports-fullmesh-jb842-ports-fullmesh'
    else:
        assert args['mode'] in ('fullmesh','hybrid')
        tag=args.get('tag','j447-ports-'+args['mode'])
        assert tag in ('j447-ports-'+args['mode'],'j447-cq-sample20k','j447-hybrid-b1-20k')
        directory=root/('ports-'+args['mode']+'-'+tag)
    contents={};truncated=[]
    if directory.is_dir():
        paths=[directory/name for name in ('summary.json','launch.json')]+[directory/('rank'+str(r)+'.log') for r in range(8)]
        paths+=sorted(directory.glob('sample-*.txt'))[:256]
        for path in paths:
            if path.is_file() and not path.is_symlink():
                raw=path.read_bytes();assert len(raw)<=4*1024*1024
                contents[str(path.relative_to(root))]=raw.decode(errors='replace')
        plog=directory/'plog'
        budget=2*1024*1024
        if plog.is_dir():
            candidates=[p for p in plog.rglob('*.log') if p.is_file() and not p.is_symlink()]
            for path in sorted(candidates,key=lambda p:p.stat().st_mtime)[-24:]:
                limit=min(65536,budget)
                if limit<=0:break
                with path.open('rb') as stream:
                    stream.seek(max(0,path.stat().st_size-limit));raw=stream.read(limit)
                name=str(path.relative_to(root));budget-=len(raw)
                if path.stat().st_size>len(raw):truncated.append(name);name+='.tail.txt'
                contents[name]=raw.decode(errors='replace')
    # 此内容由绿区包装器保存，不直接回传到 HAPI。
    emit(stage='old_failure_snapshot',source_environment='b842e680' if args['action']=='snapshot_old_failure' else args['job_id'],files=contents,truncated_files=truncated)
    raise SystemExit(0)

if args['action']=='download_allgather':
    directory=root/'allgather-job447a';files={}
    for name in ('attempt.json','result.json','bandwidth-formulas.json','build.log','run.log'):
        path=directory/name
        if path.is_file():
            assert path.stat().st_size<=4*1024*1024
            files[name]=path.read_text(errors='replace')
    emit(stage='allgather_download',files=files)
    raise SystemExit(0)

assert args['action']=='allgather'
cann=Path('/usr/local/Ascend/ascend-toolkit/latest').resolve();assert cann.name=='cann-9.2.2'
work=root/'allgather-job447a';attempt=work/'attempt.json'
if attempt.is_file():
    record=json.loads(attempt.read_text())
    emit(stage='allgather_existing_attempt',state=record.get('state'),run_started=False,attempt=str(attempt))
    raise SystemExit(0)
assert not work.exists(),'Existing incomplete directory requires inspection'
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
assert query.returncode==0 and query.stdout.count('No running processes found in NPU')==8,'Devices not confirmed idle'
rootinfo=Path('/etc/hccl_rootinfo.json');topology=Path(json.loads(rootinfo.read_text())['topo_file_path'])
identity=dict(job_id=args['job_id'],hostname=platform.node(),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
              devices=list(range(8)),cann=cann.name,rootinfo_sha256=hashlib.sha256(rootinfo.read_bytes()).hexdigest(),
              topology_sha256=hashlib.sha256(topology.read_bytes()).hexdigest())
work.mkdir();record=dict(operation='AllGather',identity=identity,state='BUILDING_TOOL',correctness_required=True)
with attempt.open('x') as stream:json.dump(record,stream,indent=2)
installed=cann/'tools/hccl_test';assert installed.is_dir()
shutil.copytree(installed,work/'hccl_test',symlinks=True)
setup='set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}\n'
setup+='unset HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT\n'

def execute(script,label,timeout):
    with (work/(label+'.log')).open('w') as output:
        process=subprocess.Popen(['bash','-s'],stdin=subprocess.PIPE,stdout=output,stderr=subprocess.STDOUT,text=True,start_new_session=True)
        try:process.communicate(script,timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10)
            return process.returncode,True
        return process.returncode,False

code,timed_out=execute(setup+'cd '+shlex.quote(str(work/'hccl_test'))+'\nmake MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/ascend-toolkit/latest -j8\n','build',240)
if code or timed_out:
    record.update(state='BUILD_FAILED',exit_code=code,timed_out=timed_out);attempt.write_text(json.dumps(record,indent=2))
    emit(stage='allgather_build',status='FAIL',exit_code=code,timed_out=timed_out,log=str(work/'build.log'))
    raise SystemExit(0)
binary=work/'hccl_test/bin/all_gather_test';assert binary.is_file() and os.access(binary,os.X_OK)
# 原样记录当前 SDK 的公式行；本地保存源码片段，HAPI 仅回传简短口径说明。
formulas=[]
for base in (work/'hccl_test/common',work/'hccl_test/opbase_test'):
    for path in base.rglob('*'):
        if not path.is_file() or path.suffix not in ('.cc','.cpp','.h','.hpp') or path.stat().st_size>512*1024:continue
        for lineno,line in enumerate(path.read_text(errors='replace').splitlines(),1):
            if any(word in line for word in ('alg_bandwidth','algBandwidth','bandWidth','bandwidth =','bandwidth=')):
                formulas.append(dict(file=str(path.relative_to(work/'hccl_test')),line=lineno,text=line.strip()[:400]))
(work/'bandwidth-formulas.json').write_text(json.dumps(formulas,indent=2))
command=['/usr/local/openmpi/bin/mpirun','--allow-run-as-root','--oversubscribe','--bind-to','none','-np','8',str(binary),
         '-p','8','-b','4K','-e','1G','-f','4','-d','int32','-w','10','-n','50','-c','1']
record.update(state='STARTING',binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),argv=command,
              requested_begin_bytes=4096,requested_end_bytes=1073741824,warmup=10,iterations=50,dtype='int32')
attempt.write_text(json.dumps(record,indent=2))
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
assert query.returncode==0 and query.stdout.count('No running processes found in NPU')==8,'Devices no longer idle'
code,timed_out=execute(setup+shlex.join(command)+'\n','run',420)
text=(work/'run.log').read_text(errors='replace');rows=[]
for line in text.splitlines():
    match=re.match(r'^\s*(\d+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*(success|failed|failure)\s*$',line,re.I)
    if match:rows.append(dict(data_size_bytes=int(match[1]),average_time_us=float(match[2]),alg_bandwidth_GBps=float(match[3]),check=match[4].lower()))
passed=code==0 and not timed_out and len(rows)==10 and all(r['check']=='success' for r in rows)
errors=[line[:700] for line in text.splitlines() if any(word in line.lower() for word in ('failed','error','exception','timeout'))][-8:]
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
record.update(state='OUTPUT_VERIFIED' if passed else 'OUTPUT_CHECK_FAILED',exit_code=code,timed_out=timed_out,rows=rows,errors=errors,
              idle_devices_after=query.stdout.count('No running processes found in NPU') if query.returncode==0 else None,
              metric='Official HCCL alg_bandwidth; formula retained in bandwidth-formulas.json',
              path_scope='AllGather default routing; not proof that explicit URMA Clos lanes are saturated')
attempt.write_text(json.dumps(record,indent=2));(work/'result.json').write_text(json.dumps(record,indent=2))
emit(stage='hccl_allgather_result',status='PASS' if passed else 'FAIL',operation='AllGather',devices=8,dtype='int32',warmup=10,iterations=50,
     exit_code=code,timed_out=timed_out,rows=rows,errors=errors,idle_devices_after=record['idle_devices_after'],
     binary_sha256=record['binary_sha256'],metric=record['metric'],report=str(work/'result.json'))
