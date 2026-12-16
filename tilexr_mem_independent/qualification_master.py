"""Launch MPI through a task-owned SSH-to-container adapter and bound the official qualification."""
import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

config=__CONFIG__
action=sys.argv[1]
hostroot=Path(config['master_root'])
qroot=Path(config['root'])/'qualification'
nodes=config['nodes']

def mpi(phase,timeout):
    env=dict(os.environ,TILEXR_TEST_RUN_ID=config['run_id'],MEGAMOE_TEST_ROOT=config['root'],
             MPIEXEC_PORT_RANGE='52800:52831',MPICH_PORT_RANGE='52800:52831',HYDRA_LAUNCHER='ssh')
    argv=['/usr/local/mpi/bin/mpiexec','-launcher','ssh','-launcher-exec',str(hostroot/'ssh-container.py'),
      '-hosts',','.join(n['host']+':8' for n in nodes),'-ppn','8','-n','16',
      nodes[0]['python'],str(qroot/('rank-launch-'+config['attempt']+'.py')),phase]
    (hostroot/(phase+'-command.json')).write_text(json.dumps(argv))
    with (hostroot/(phase+'-mpi.log')).open('x') as log:
        p=subprocess.Popen(argv,env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
        try:rc=p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:p.wait(timeout=5)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
            rc=124
    text=(hostroot/(phase+'-mpi.log')).read_text(errors='replace')
    records=[]
    for line in text.splitlines():
        try:row=json.loads(line)
        except ValueError:continue
        if isinstance(row,dict) and row.get('phase')==phase and 'rank' in row:records.append(row)
    return dict(exit=rc,ranks=records,mpi_tail=[line[:300] for line in text.splitlines() if not line.startswith('{')][-8:])

if action=='prepare':
    hostroot.mkdir(exist_ok=False)
    launcher='''#!/usr/bin/python3
import os,sys,shlex,json,socket
from pathlib import Path
config=CONFIG
args=sys.argv[1:]
lookup={n['host']:n for n in config['nodes']}
positions=[i for i,a in enumerate(args) if a in lookup]
assert len(positions)==1,'Unexpected MPI launcher arguments'
i=positions[0];node=lookup[args[i]]
rest=args[i+1:]
(Path(config['master_root'])/('launcher-args-'+str(os.getpid())+'.json')).write_text(json.dumps(args))
assert rest,'Missing Hydra proxy command'
# Hydra may quote the executable, or supply the entire remote command as one argument.
rest=shlex.split(rest[0])+rest[1:]
assert rest and rest[0]=='/usr/local/mpi/bin/hydra_pmi_proxy','Only the configured Hydra proxy launch is allowed'
assert '--control-port' in rest,'Missing Hydra control endpoint'
endpoint_index=rest.index('--control-port')+1
assert endpoint_index<len(rest),'Missing Hydra control endpoint value'
advertised,port=rest[endpoint_index].rsplit(':',1)
coordinator=config.get('coordinator',config['nodes'][0])['host']
assert advertised in {socket.gethostname(),coordinator},'Unexpected MPI coordinator'
assert port.isdigit() and 52800<=int(port)<=52831,'Unexpected MPI control port'
rest[endpoint_index]=coordinator+':'+port
proxy=config['root']+'/qualification/mpi/bin/hydra_pmi_proxy'
command='export LD_LIBRARY_PATH='+shlex.quote(config['root']+'/qualification/mpi/lib')+':${LD_LIBRARY_PATH:-}; exec '+shlex.join([proxy]+rest[1:])
remote=shlex.join(['docker','exec','-i','-e','TILEXR_TEST_RUN_ID='+config['run_id'],'-e','MEGAMOE_TEST_ROOT='+config['root'],
 node['container'],'bash','-c',command])
os.execvp('ssh',['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],remote])
'''.replace('CONFIG',repr(config))
    p=hostroot/'ssh-container.py';p.write_text(launcher);p.chmod(0o700)
    setup='''import base64,subprocess,sys
from pathlib import Path
root=Path(ROOT)/'qualification'
(root/('rank-launch-'+ATTEMPT+'.py')).write_bytes(base64.b64decode(RANK64))
code=base64.b64decode('I2RlZmluZSBNUElDSF9TS0lQX01QSUNYWCAxCiNpbmNsdWRlIDxtcGkuaD4KI2luY2x1ZGUgPGNzdGRpbz4KaW50IG1haW4oaW50IGFyZ2MsY2hhcioqYXJndikgewogTVBJX0luaXQoJmFyZ2MsJmFyZ3YpO2ludCByPTAsbj0wOwogTVBJX0NvbW1fcmFuayhNUElfQ09NTV9XT1JMRCwmcik7TVBJX0NvbW1fc2l6ZShNUElfQ09NTV9XT1JMRCwmbik7CiBwcmludGYoIntcInN0YWdlXCI6XCJtcGlfaGVsbG9cIixcInJhbmtcIjolZCxcIndvcmxkXCI6JWR9XG4iLHIsbik7CiBNUElfRmluYWxpemUoKTtyZXR1cm4gMDsKfQo=').decode()
(root/('mpi_hello-'+ATTEMPT+'.cpp')).write_text(code)
argv=['g++','-std=c++14','-I'+str(root/'mpi/include'),str(root/('mpi_hello-'+ATTEMPT+'.cpp')),'-L'+str(root/'mpi/lib'),
 '-Wl,-rpath,'+str(root/'mpi/lib'),'-lmpi','-o',str(root/('mpi_hello-'+ATTEMPT))]
p=subprocess.run(argv,capture_output=True,text=True,timeout=35)
if p.returncode:print(p.stderr[-1000:]);raise SystemExit(1)
print('CPU_MPI_HELPER_READY')
'''.replace('ROOT',repr(config['root'])).replace('RANK64',repr(config['rank64'])).replace('ATTEMPT',repr(config['attempt']))
    for node in nodes:
        code='import base64;exec(base64.b64decode('+repr(base64.b64encode(setup.encode()).decode())+'))'
        cmd=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code])
        p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
                          'root@'+node['host'],cmd],capture_output=True,text=True,timeout=55)
        (hostroot/('setup-%d.log'%node['suffix'])).write_text(p.stdout+p.stderr)
        assert p.returncode==0,'CPU MPI helper compilation failed: '+p.stdout[-500:]
    result=mpi('smoke',80)
    seen=[r['hello'][0] for r in result['ranks'] if len(r.get('hello',[]))==1 and r.get('exit')==0]
    result['status']='PASS' if result['exit']==0 and len(seen)==16 and {r['rank'] for r in seen}==set(range(16)) and all(r['world']==16 for r in seen) else 'NOT_PASS'
    (hostroot/'smoke-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    if result['status']!='PASS':raise SystemExit(1)
elif action=='run':
    assert json.loads((hostroot/'smoke-result.json').read_text())['status']=='PASS'
    with (hostroot/'baseline-reservation.json').open('x') as f:f.write(json.dumps(dict(run_id=config['run_id'],started=time.time())))
    result=mpi('baseline',220)
    ranks=result['ranks']
    result['processes_passed']=len(ranks)==16 and {r['rank'] for r in ranks}==set(range(16)) and all(r['exit']==0 for r in ranks)
    result['correctness_observed']=result['processes_passed'] and all(r['positive'] and not r['errors'] for r in ranks)
    result['status']='PASS' if result['exit']==0 and result['correctness_observed'] else 'NOT_PASS'
    (hostroot/'baseline-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
elif action=='cleanup':
    import signal
    def owned():
        values={}
        for path in Path('/proc').iterdir():
            if not path.name.isdigit():continue
            try:
                env=dict(v.split(b'=',1) for v in (path/'environ').read_bytes().split(bytes([0])) if b'=' in v)
                tick=(path/'stat').read_text().rsplit(')',1)[1].split()[19]
            except (OSError,ValueError,IndexError):continue
            if env.get(b'TILEXR_TEST_RUN_ID')==config['run_id'].encode() and env.get(b'MEGAMOE_TEST_ROOT')==config['root'].encode():
                values[int(path.name)]=tick
        return values
    captured=owned()
    for sig in [signal.SIGTERM,signal.SIGKILL]:
        current=owned()
        for pid,tick in captured.items():
            if current.get(pid)==tick:
                try:os.kill(pid,sig)
                except ProcessLookupError:pass
        if sig==signal.SIGTERM and captured:time.sleep(3)
    remaining=owned()
    print(json.dumps(dict(captured=len(captured),owned_remaining=len(remaining),remaining_pids=sorted(remaining))))
else:raise ValueError('Unknown qualification master action')
