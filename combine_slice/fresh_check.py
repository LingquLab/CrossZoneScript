"""Read occupancy of the explicitly authorized EP64 hosts and preserved test artifacts."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

REMOTE=r'''
import concurrent.futures,hashlib,importlib.util,json,pathlib,subprocess,sys
cache=pathlib.Path('/tmp/combine-slice-e5b6781b-run');cache.mkdir(exist_ok=True)
checker=cache/'fresh-check-npu.py';checker.write_text(NPU_SOURCE)
spec=importlib.util.spec_from_file_location('fresh_npu',checker);npu=importlib.util.module_from_spec(spec);sys.modules[spec.name]=npu;spec.loader.exec_module(npu)
inventory=json.loads((cache/'env_list.json').read_text())
assert [e['host'] for e in inventory['environments']]==['7.248.102.'+str(i) for i in range(57,65)]
snapshot=npu.check_targets(npu.parse_config_data(inventory),max_workers=8)
def one(node):
 code='NODE='+str(node)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=30)
 return json.loads(p.stdout) if p.returncode==0 else dict(node=node,query_failed=True,owned_remaining=None)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(read_only=True,tests_started=False,safe_to_use=snapshot.get('safe_to_use'),checked_at=snapshot.get('checked_at'),occupancy=[dict(name=n['name'],status=n['status']) for n in snapshot.get('environments',snapshot.get('targets',[]))],nodes=nodes)))
'''
CPU=r'''
import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
owned=[]
for p in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=p.read_bytes().split(b'\0')
 except OSError:continue
 if ('MEGAMOE_TEST_ROOT='+str(root)).encode() in env:owned.append(int(p.parent.name))
worker=root/'worker_split.py'
print(json.dumps(dict(node=NODE,owned_remaining=len(owned),root_exists=root.exists(),main_exists=(root/'main-d488218/src').is_dir(),candidate_exists=(root/'candidate-7f679f3/src').is_dir(),worker_sha256=hashlib.sha256(worker.read_bytes()).hexdigest() if worker.exists() else None)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent
    driver=json.loads((root/'runs/combine-slice-split-run/2/execution/execution.json').read_text());assert driver['status']=='EXITED'
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('fresh_check_helpers',here/'run.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    engine=m.load('fresh_check_engine',here.parent/'hybrid_bench/run.py')
    result=m.invoke(args,'NPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nCPU='+repr(CPU)+'\n'+REMOTE,70)
    result['previous_driver_status']=driver['status']
    (root/'combine-slice-fresh-20261217-preflight.json').write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
