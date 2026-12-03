"""Compare ordinary and IPC owner memory on one .188 RDMA connection."""
import json
import shlex

from run import DEPS, HERE, TOOLKIT, ssh

LOG = 'ep16-mr-probe-green.log'
ROOT = '/root/ubx-ep16-hybrid-66c865831234/mr-probe'
build = r'''
set -e
root=$1; runtime=$2; toolkit=$3
source "$toolkit" >/dev/null 2>&1
mkdir "$root"
cat > "$root/probe.cpp"
arch="$(uname -m)"
g++ -std=c++14 -Wall -Wextra -Werror "$root/probe.cpp" -I"$runtime/include" \
    -I"$ASCEND_HOME_PATH/include" -I"$ASCEND_HOME_PATH/$arch-linux/include" \
    -L"$runtime/lib" -L"$runtime/lib64" -L"$ASCEND_HOME_PATH/lib64" \
    -L"$ASCEND_HOME_PATH/$arch-linux/lib64" \
    -ltile-comm -lascendcl -ldl -o "$root/probe" > "$root/build.log" 2>&1
'''
result = ssh(['bash','-c',build,'bash',ROOT,DEPS+'/runtime-install',TOOLKIT], LOG, timeout=60,
             data=(HERE/'mr_probe.cpp').read_bytes())
if result.returncode:
    print(json.dumps(dict(build_exit=result.returncode)))
    raise SystemExit(0)
helpers = (HERE/'run_remote.py').read_text().split('\nroot = Path(sys.argv[1])',1)[0]
helpers = helpers.replace('pool.map(device_occupants, range(16))','pool.map(device_occupants, (0, 6))')
probe = r'''
root=Path(sys.argv[1])
busy=occupants()
cleanup=clear_occupants(busy, follow_original_pids=True) if busy else {}
assert not occupants()
for port in range(48700,49200,30):
    try:
        for candidate in (port+2,port+15):
            with socket.socket() as sock:
                sock.bind(('0.0.0.0',candidate))
        break
    except OSError:
        continue
else:
    raise RuntimeError('probe socket unavailable')
processes=[]
logs={}
try:
    for rank in range(2):
        with (root/f'rank{rank}.log').open('w') as log:
            processes.append(subprocess.Popen([str(root/'probe'),str(rank),str(port),'indep_ub'],
                                               stdout=log,stderr=subprocess.STDOUT))
    for rank,child in enumerate(processes):
        code=child.wait(timeout=55)
        lines=(root/f'rank{rank}.log').read_text(errors='replace').splitlines()
        logs[rank]=dict(exit=code, observed={x.split()[1]:int(x.split()[2])
                        for x in lines if x.startswith('PROBE ')},
                        error=[re.sub(r'[^\x20-\x7e]',' ',x)[:110] for x in lines[-3:]
                               if 'registration failed' in x or re.match(r'^[A-Za-z].*: -?\d+$',x)])
finally:
    for child in processes:
        if child.poll() is None:
            child.terminate()
    for child in processes:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
print(json.dumps(dict(cleanup=cleanup, ranks=logs),separators=(',',':')))
'''
shell = ('source '+shlex.quote(TOOLKIT)+' >/dev/null 2>&1 && export LD_LIBRARY_PATH='
         +shlex.quote(DEPS+'/runtime-install/lib:'+DEPS+'/runtime-install/lib64')
         +':"${LD_LIBRARY_PATH:-}" && exec '+shlex.join(['python3','-',ROOT]))
result = ssh(['bash','-lc',shell],LOG,timeout=145,data=(helpers+'\n'+probe).encode())
print(result.stdout.decode().strip() if result.returncode==0 else json.dumps(dict(probe_exit=result.returncode)))
