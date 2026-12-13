"""Validate the native MPI distribution and run a CPU-only 64-rank mapping check."""
import json
from build import HERE, SESSION
from connection import connect, execute, inputs

PROBE = r'''import concurrent.futures, json, os, re, shutil, socket, subprocess, sys
from pathlib import Path
base=Path.cwd()
nodes=sys.argv[1:]
def host(ip):
    ssh=["ssh","-nT","-oBatchMode=yes","-oStrictHostKeyChecking=yes","-oConnectTimeout=6","root@"+ip]
    out=subprocess.check_output(ssh+["hostname"],stderr=subprocess.DEVNULL,text=True,timeout=12)
    return out.strip().splitlines()[-1]
env=dict(os.environ,PATH="/usr/local/mpi/bin:"+os.environ["PATH"],LD_LIBRARY_PATH="/usr/local/mpi/lib:"+os.environ.get("LD_LIBRARY_PATH",""))
ver=subprocess.run(["/usr/local/mpi/bin/mpirun","--version"],env=env,capture_output=True,text=True,timeout=15)
version=(ver.stdout+" "+ver.stderr).strip()
if re.search(r'Open\s*MPI|OpenRTE|Open MPI|Open-MPI|Hmpi|Open MPI Project',version,re.I): flavor="openmpi"
elif re.search(r'HYDRA|MPICH|Intel\(R\) MPI',version,re.I): flavor="hydra"
else: raise RuntimeError("unrecognized MPI version: "+version[:150])
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: names=list(pool.map(host,nodes))
if len(set(names))!=8: raise ValueError("expected eight distinct hostnames")
config={"flavor":flavor,"names":names,"nodes":nodes}
driver=Path("/usr/local/Ascend/driver/version.info")
match=re.search(r"(?mi)^Version\s*=\s*([\w.()-]+)",driver.read_text())
if not match: raise RuntimeError("driver version unavailable")
config["driver"]=match[1]
(base/"placement.json").write_text(json.dumps(config))
(base/"mpi.hosts").write_text("".join(ip+" slots=8\n" for ip in nodes))
(base/"hydra.hosts").write_text("".join(ip+":8\n" for ip in nodes))
job=subprocess.run(["python3",str(base/"mpi_rank.py"),"smoke"],env=env,capture_output=True,text=True,timeout=140)
(base/"mpi-smoke.log").write_text(job.stdout+"\n"+job.stderr)
ranks={int(a):b for a,b in re.findall(r"(?m)^TILEXR_RANK (\d+) (\S+)$",job.stdout)}
if job.returncode or ranks!={i:names[i//8] for i in range(64)}:
    lines=[l for l in job.stderr.splitlines() if l.strip()][:4]
    print("T7 MPI smoke failed rc=%s ranks=%d evidence=%s" % (job.returncode,len(ranks)," ".join(lines)[:340]),flush=True)
    sys.exit(1)
(base/"mpi.ok").write_text(json.dumps(config))
print("T7 "+json.dumps({"mpi":flavor,"version":version.splitlines()[0][:130],"driver":config["driver"],"cpu_ranks":len(ranks),"nodes":len(names)}))'''


def main():
    args,nodes = inputs()
    base=json.loads((SESSION/"build.json").read_text())["base"]
    with connect(args) as jump:
        execute(jump,nodes[0],["bash","-c",'set -e; cd "$1"; cat > mpi_rank.py.new; chmod 700 mpi_rank.py.new; mv mpi_rank.py.new mpi_rank.py',"tilexr",base],
                data=(HERE/"mpi_rank.py").read_bytes())
        checked = "try:\n" + "\n".join("    "+s for s in PROBE.splitlines()) + "\nexcept Exception as exc:\n    print('T7 '+type(exc).__name__+': '+str(exc)[:380],flush=True)\n    raise SystemExit(1)\n"
        rows=execute(jump,nodes[0],["bash","-c",'cd "$1" && shift && exec python3 - "$@"',"tilexr",base,*nodes],data=checked.encode(),timeout=180)
        if len(rows)!=1: raise RuntimeError("missing MPI smoke result")
        print(rows[0])


if __name__=="__main__":
    main()
