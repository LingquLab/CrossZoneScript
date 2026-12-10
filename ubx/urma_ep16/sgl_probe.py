"""Run the pinned EP16 three-SGE hardware probe and retain per-rank evidence.

Reuse the bandwidth runner's RootInfo preparation and authorized occupancy
cleanup. Save worker logs on the target and return only a compact result.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

REMOTE = r'''
import json, os, pathlib, subprocess, sys, threading, time
root=pathlib.Path(sys.argv[1]); revision=sys.argv[2]; port=int(sys.argv[3]); attempt=int(sys.argv[4])
probe=root/'dispatch-build/ubx_dispatch_ep16_urma_sge_probe'
assert (root/'build-revision').read_text().strip()==revision
assert (root/'build-status.txt').read_text().strip()=='complete 0'
assert probe.is_file()
out=root/('sgl-probe-attempt'+str(attempt));out.mkdir()
helpers['ROOT']=root/'sgl-probe-topology';helpers['ROOT'].mkdir(exist_ok=True)
route=helpers['rootinfo']('same_zone_across_4p')
cleanup=helpers['release'](list(range(16)))
(out/'cleanup.json').write_text(json.dumps(cleanup))
sys.path.insert(0,str(root/'source/dispatch/dispatch-release/tests/hardware'))
from control_plane import Gate, Handler, Server
server=Server(('127.0.0.1',port),Handler);server.gate=Gate(str(port),nodes=16)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
env=os.environ.copy();env.update(TILEXR_ENABLE_IPC='1',TILEXR_ENABLE_UDMA='1',TILEXR_UDMA_USE_PEER_MEM='0')
env['TILEXR_UDMA_ROOTINFO_PATH']=str(route)
env['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join(['port_count:4','port_count:4','local_peer_xor:1','local_peer_xor:2','local_peer_xor:3']*4)
env['TILEXR_COMM_ID']='127.0.0.1:'+str(port+40)
workers=[];logs=[]
try:
    for rank in range(16):
        log=(out/('rank'+str(rank)+'.log')).open('w');logs.append(log)
        workers.append(subprocess.Popen([str(probe),str(rank),str(rank),str(port),str(root/'dispatch-build/ubx_dispatch_ep16.o')],env=env,stdout=log,stderr=subprocess.STDOUT))
    deadline=time.monotonic()+300
    while time.monotonic()<deadline:
        statuses=[w.poll() for w in workers]
        if all(s==0 for s in statuses):break
        if any(s not in (None,0) for s in statuses):raise RuntimeError('probe workers failed: '+str(statuses))
        time.sleep(.2)
    else:raise TimeoutError('probe workers timed out')
    for log in logs:log.flush()
    for rank in range(16):
        assert 'three-SGE URMA probe PASS' in (out/('rank'+str(rank)+'.log')).read_text(),rank
finally:
    server.gate.abort('probe complete')
    for worker in workers:
        if worker.poll() is None:worker.terminate()
    deadline=time.monotonic()+5
    for worker in workers:
        try:worker.wait(timeout=max(.1,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:worker.kill();worker.wait(timeout=5)
    for log in logs:log.close()
    server.shutdown();thread.join(timeout=5)
result={'passed':True,'revision':revision,'ranks':16,'wqe_sge_count':3,'wqe_bytes':128,'payload_bytes':3648,'output_checks':'receiver-owned hidden/weights/flag with peer-specific bytes; CQ completion on all ranks','cleanup':cleanup,'evidence':str(out),'cann_home':os.environ.get('ASCEND_HOME_PATH')}
(out/'result.json').write_text(json.dumps(result))
print(json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    host=args.get('host','root@90.90.93.184');assert host in ('root@90.90.93.84','root@90.90.93.184')
    attempt=int(args.get('attempt',1));assert 1<=attempt<=99
    root='/root/ubx-ep16-urma-'+revision[:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    port=47000+(int(revision[:4],16)%1000)+attempt
    setup='''set -e
for candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
 if [ -f "$candidate" ]; then source "$candidate" >/dev/null 2>&1; break; fi
done
'''
    setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
    command=['bash','-lc',setup+'exec '+shlex.join(['python3','-',root,revision,str(port),str(attempt)])]
    helper_source=(Path(__file__).parent.parent/'urma_bandwidth/remote_run.py').read_text()
    payload='helpers={"__name__":"sgl_helpers"}\nexec('+repr(helper_source)+',helpers)\n'+REMOTE
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(command)],input=payload.encode(),capture_output=True,timeout=600)
    Path('urma-ep16-sgl-probe.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('SGL probe failed; evidence retained in urma-ep16-sgl-probe.green.log')
    output=result.stdout.decode().strip();assert len(output.encode())<2500
    print(output)


if __name__=='__main__':main()
