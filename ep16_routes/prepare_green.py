"""Stage an isolated diagnostic overlay without modifying the benchmark deployment."""
import base64
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

runner=Path(__file__).with_name("runner.py").read_text()
cpp=Path(__file__).with_name("endpoint_probe.cpp").read_text()
node='import os,subprocess,json,hashlib\nfrom pathlib import Path\nindex=int(os.environ["EP16_NODE"])\nbase=Path("/dev/shm/ep16-send-4abdd6b8-v1-node"+str(index))\nroot=Path("/dev/shm/ep16-routeprobe-4abdd6b8-v1-node"+str(index))\nroot.mkdir(exist_ok=False)\nfor name in ["src","tmp","logs"]:(root/name).mkdir()\n(root/"site").symlink_to(base/"site",target_is_directory=True)\n(root/"src/probe_runner.py").write_text(RUNNER_SOURCE)\n(root/"src/endpoint_probe.cpp").write_text(CPP_SOURCE)\n(root/"revision.txt").write_text((base/"revision.txt").read_text())\n(root/"runtime_preflight.json").write_text(json.dumps(dict(exit=0,mode="graph-query-only")))\nenv=dict(os.environ,TMPDIR=str(root/"tmp"))\ncommand=\'source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh && g++ -std=c++17 -O2 -shared -fPIC -I"$ASCEND_HOME_PATH/include" endpoint_probe.cpp -L"$ASCEND_HOME_PATH/lib64" -lhccl_fwk -lhccl -o ../endpoint_probe.so\'\nwith (root/"logs/build.log").open("w") as log:\n r=subprocess.run(["bash","-c",command],cwd=root/"src",env=env,stdout=log,stderr=subprocess.STDOUT,timeout=60)\nresult=dict(node=index,root=str(root),compile_exit=r.returncode)\nif r.returncode:result["errors"]=[s[:350] for s in (root/"logs/build.log").read_text().splitlines() if "error" in s.lower()][-4:]\nprint(json.dumps(result))\n'
node=node.replace("RUNNER_SOURCE",repr(runner)).replace("CPP_SOURCE",repr(cpp))
compile(node,"prepare_node","exec")
remote="""import subprocess,shlex,concurrent.futures,json
NODE64=NODE_PLACEHOLDER
def query(i):
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote("import base64;exec(base64.b64decode("+repr(NODE64)+"))")
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=60)
 assert r.returncode==0,'probe staging failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:print(json.dumps(list(p.map(query,[0,1]))))
"""
remote=remote.replace("NODE_PLACEHOLDER",repr(base64.b64encode(node.encode()).decode()))
print(run_jump("python3 -",input_data=remote.encode(),timeout=90))
