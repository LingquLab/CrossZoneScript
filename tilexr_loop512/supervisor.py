"""Run eight native ranks in the selected container with a bounded, ownership-tagged lifetime."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import time

config=__CONFIG__
index=int(os.environ['TILEXR_NODE_INDEX'])
node=config['nodes'][index]
root=Path(config['root']);output=root/config['name']
output.mkdir(exist_ok=False)
state_path=output/'state.json'
state=dict(run_id=config['run_id'],revision=config['revision'],node=index,status='STARTING',started=time.time())

def save():
    temporary=state_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state));temporary.replace(state_path)

def tick(pid):
    try:return Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[19]
    except (OSError,IndexError):return None

children=[];logs=[]
save()
try:
    for relative,digest in config['sha256'].items():
        assert hashlib.sha256((root/'install'/relative).read_bytes()).hexdigest()==digest
    env=dict(os.environ,TILEXR_TEST_RUN_ID=config['run_id'],MEGAMOE_TEST_ROOT=str(root),
             TILEXR_COMM_ID=config['master']+':'+str(config['comm_port']),PYTHONDONTWRITEBYTECODE='1',OMP_NUM_THREADS='1')
    for local in range(8):
        rank=index*8+local
        argv=[str(root/'install/bin/tilexr_peer_send_host'),'16',str(rank),str(local),config['master'],
              str(config['control_port']),str(config['domain']),str(config.get('sender_rank',0)),'--single-packet-loop']
        command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH='''+shlex.quote(str(root/'install/lib'))+''':"$LD_LIBRARY_PATH"
exec '''+shlex.join(argv)
        log=(output/('rank%02d.log'%rank)).open('x');logs.append(log)
        child=subprocess.Popen(['bash','-c',command],env=env,stdout=log,stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL,start_new_session=True)
        children.append(dict(rank=rank,process=child,pid=child.pid,tick=tick(child.pid)))
    state['status']='RUNNING';save()
    deadline=time.monotonic()+530
    while time.monotonic()<deadline:
        state['ranks']=[dict(rank=c['rank'],pid=c['pid'],exit=c['process'].poll()) for c in children]
        save()
        codes=[c['process'].poll() for c in children]
        if all(code is not None for code in codes):
            state.update(status='EXITED',exit=0 if all(code==0 for code in codes) else 1);break
        if any(code is not None and code!=0 for code in codes):
            state.update(status='EXITED',exit=1,reason='RANK_FAILED');break
        time.sleep(0.5)
    else:state.update(status='EXITED',exit=124,reason='NATIVE_BATCH_TIMEOUT')
except Exception as exc:
    state.update(status='LAUNCH_FAILED',exit=125,error=str(exc)[:250])
finally:
    for child in children:
        p=child['process']
        if p.poll() is None and child['tick'] is not None and tick(p.pid)==child['tick']:
            p.terminate()
    deadline=time.monotonic()+4
    while time.monotonic()<deadline and any(c['process'].poll() is None for c in children):time.sleep(0.1)
    for child in children:
        p=child['process']
        if p.poll() is None and child['tick'] is not None and tick(p.pid)==child['tick']:p.kill()
    for child in children:
        try:child['process'].wait(timeout=2)
        except subprocess.TimeoutExpired:pass
    for log in logs:log.close()
    state['ended']=time.time();save()
