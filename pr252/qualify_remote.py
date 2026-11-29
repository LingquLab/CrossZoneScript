"""One-shot HCCL baseline with bounded owned-process cleanup and retained logs."""
from pathlib import Path
import subprocess,os,fcntl,json,signal,shutil,hashlib,time
ROOT=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
result={'host':'ma-0','devices':list(range(8)),'mode':'aiv_only','deviceTestsRun':False}
fds=[];process=None
def occupancy(tag):
    rows=[]
    for device in range(8):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=20)
        (ROOT/(tag+'-occupancy-%d.log'%device)).write_text(p.stdout+p.stderr)
        rows.append(p.returncode==0 and 'No process in device.' in p.stdout)
    return rows
try:
    for path in ['/tmp/tilexr-ccu-host.lock']+['/tmp/shmem-benchmark-npu-locks/npu-%d.lock'%i for i in range(8)]:
        fd=os.open(path,os.O_RDWR);fds.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert all(occupancy('hccl-pre')),'devices busy or indeterminate'
    work=ROOT/'official-hccl'
    if not work.exists():shutil.copytree('/usr/local/Ascend/ascend-toolkit/latest/toolkit/tools/hccl_test',work,symlinks=True)
    with (ROOT/'hccl-build.log').open('w') as output:
        built=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh; make -j4 all_reduce_test MPI_HOME=/usr/local/openmpi ASCEND_DIR="$ASCEND_HOME_PATH"'],cwd=work,stdout=output,stderr=subprocess.STDOUT,timeout=240)
    result['buildExitCode']=built.returncode
    if built.returncode:
        result['buildErrorTail']=(ROOT/'hccl-build.log').read_text(errors='replace').splitlines()[-18:]
        raise RuntimeError('official HCCL build failed before device launch')
    binary=work/'bin/all_reduce_test';assert binary.is_file()
    result['binarySha256']=hashlib.sha256(binary.read_bytes()).hexdigest()
    stamp=ROOT/'hccl-launch-started.json'
    assert not stamp.exists(),'qualification already launched: inspect saved result, never replay'
    args=['/usr/local/openmpi/bin/mpirun','--allow-run-as-root','-np','8','--bind-to','none',str(binary),'-b','8K','-e','8M','-f','2','-g','1','-n','5','-w','2','-c','1','-a','aiv_only']
    result['argv']=args
    stamp.write_text(json.dumps({'time':time.time(),'argv':args}))
    command='source /usr/local/Ascend/ascend-toolkit/set_env.sh; exec "$@"'
    with (ROOT/'hccl-run.log').open('w') as output:
        process=subprocess.Popen(['bash','-c',command,'hccl-qualification',*args],stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
        result['pid']=process.pid;result['deviceTestsRun']=True
        try:result['exitCode']=process.wait(timeout=240)
        except subprocess.TimeoutExpired:
            result['timedOut']=True;os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10);result['forcedExit']=True
            result['exitCode']=process.returncode
    text=(ROOT/'hccl-run.log').read_text(errors='replace')
    result['logTail']=text.splitlines()[-28:]
    result['correctnessLines']=[line for line in text.splitlines() if any(s in line.lower() for s in ['success','failed','correct','error'])][-25:]
    result['postIdle']=occupancy('hccl-post')
    result['processExited']=process.poll() is not None
    result['status']='execution-complete-requires-correctness-review'
except Exception as error:
    result['status']='failed';result['errorClass']=type(error).__name__;result['detail']=str(error)[:800]
finally:
    if process is not None and process.poll() is None:
        os.killpg(process.pid,signal.SIGTERM)
        try:process.wait(timeout=35)
        except subprocess.TimeoutExpired:result['terminationUnconfirmed']=True
    (ROOT/'hccl-qualification-result.json').write_text(json.dumps(result,indent=2))
    for fd in reversed(fds):os.close(fd)
print(json.dumps(result))
raise SystemExit(0 if result.get('exitCode')==0 and not result.get('timedOut') and all(result.get('postIdle',[])) else 1)
