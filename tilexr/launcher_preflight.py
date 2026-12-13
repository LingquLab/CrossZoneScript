"""Check supported rank placement paths while the local suites run."""
import json
import shlex
from connection import connect, execute, inputs
from build import SESSION


def main():
    args, nodes = inputs()
    info = json.loads((SESSION/"build.json").read_text())
    base = info["base"]
    script = r'''import concurrent.futures, glob, json, os, shutil, subprocess, sys
from pathlib import Path
base=Path(sys.argv[1])
tools=[shutil.which(s) for s in ('mpirun','mpiexec','mpiexec.hydra')]
for pattern in ('/usr/lib64/*mpi*/bin/mpirun','/usr/lib/*mpi*/bin/mpirun','/opt/*mpi*/bin/mpirun','/usr/local/*mpi*/bin/mpirun','/opt/*mpi*/bin/mpiexec'):
    tools.extend(glob.glob(pattern))
def check(host):
    try:
        out=subprocess.run(['ssh','-nT','-oBatchMode=yes','-oPasswordAuthentication=no','-oStrictHostKeyChecking=yes','-oConnectTimeout=5','root@'+host,'true'],stdin=subprocess.DEVNULL,capture_output=True,timeout=8)
        return out.returncode == 0
    except (OSError,subprocess.TimeoutExpired):
        return False
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    reach=list(pool.map(check,sys.argv[2:]))
print("T7 "+json.dumps({"python":sys.version.split()[0],"marker":(base/"build.ok").is_file(),"mpi":[t for t in tools if t and os.access(t,os.X_OK)],"ssh_ok":reach}))'''
    with connect(args) as jump:
        argv = ["python3","-c",script,base,*nodes]
        pin,pout,perr = jump.exec_command(shlex.join(argv),timeout=35)
        pin.channel.shutdown_write()
        rows=[l[3:] for l in pout.read().decode().splitlines() if l.startswith("T7 ")]
        if pout.channel.recv_exit_status() or len(rows)!=1:
            raise RuntimeError("jump preflight did not return one record")
        leader=execute(jump,nodes[0],argv,timeout=35)
        if len(leader)!=1: raise RuntimeError("leader preflight did not return one record")
        print(json.dumps({"jump":json.loads(rows[0]),"leader":json.loads(leader[0])}))


if __name__=="__main__":
    main()
