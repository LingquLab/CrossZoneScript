"""Stage an isolated diagnostic overlay without modifying the benchmark deployment."""
import base64
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

runner=(Path(__file__).with_name("runner.py")).read_text()
node='import io\nimport hashlib\nimport json\nimport shutil\nfrom pathlib import Path\nimport os\nindex=int(os.environ["EP16_NODE"])\nbase=Path("/dev/shm/ep16-send-4abdd6b8-v1-node"+str(index))\nroot=Path("/dev/shm/ep16-memprobe-4abdd6b8-v1-node"+str(index))\nroot.mkdir(exist_ok=False)\n(root/"src").mkdir()\nshutil.copytree(base/"src/deep_gemm",root/"src/deep_gemm")\nfor name in ["tmp","logs"]: (root/name).mkdir()\n(root/"site").symlink_to(base/"site",target_is_directory=True)\n(root/"revision.txt").write_text((base/"revision.txt").read_text())\np=root/"src/deep_gemm/include/deep_gemm/ep16_send.hpp"\noriginal=p.read_text()\nstart=original.index("    const Route route(rank, worker);",original.index("__global__"))\nend=original.index("    mega_moe::PipelineTimer<true>::mark(lane + 1);",start)\nreplacement="""    const uint64_t control = asc_load_dev(ticks + 63);\n    const uint32_t peer = control & 31;\n    const uint32_t senders = control >> 8;\n    if (worker == 0 && rank < senders) {\n        Route route(rank, 0);\n        route.peer = peer;\n        send_mem(buf, offsets, route, trace);\n    }\n"""\nchanged=original[:start]+replacement+original[end:]\np.write_text(changed)\n(root/"src/probe_runner.py").write_text(RUNNER_SOURCE)\nrecord=dict(base_revision=(root/"revision.txt").read_text().strip(),\n            overlay="single MEM worker, destination and active sender count from ticks[0,63]",\n            header_sha256=hashlib.sha256(changed.encode()).hexdigest(),\n            runner_sha256=hashlib.sha256(RUNNER_SOURCE.encode()).hexdigest())\n(root/"probe-manifest.json").write_text(json.dumps(record,indent=2))\n(root/"runtime_preflight.json").write_text(json.dumps(dict(exit=0,base_extension_preflight=json.loads((base/"runtime_preflight.json").read_text()))))\nprint(json.dumps(dict(node=index,root=str(root),manifest=record)))\n'
node=node.replace("RUNNER_SOURCE",repr(runner))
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
