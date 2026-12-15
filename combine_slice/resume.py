"""One controlled resume after unexplained SIGTERM, preserving the two validated G0 cases."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CPU = r'''
import hashlib,json,pathlib,re
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
old=root/'worker_slice.py'
digest=hashlib.sha256(old.read_bytes()).hexdigest()
assert digest in ['f02644f75ac2fd498436ceced9d15d51e61f7699e7a24cace10c1127f5c0d199',NEW_HASH]
previous=pathlib.Path('/dev/shm/combine-slice-e5b6781b-20261215-a2-node'+str(NODE))/'main_before_a2'
text=(previous/'worker.log').read_text()
assert len(text)<32000 and 'ProcessExitedException:' in text and 'signal SIGTERM' in text
assert not re.search(r'AssertionError:|RuntimeError:|ValueError:|TypeError:|NameError:|SIGSEGV|SIGABRT|MISMATCH',text)
records=[json.loads(p.read_text()) for p in previous.glob('rank*.json')]
assert sorted(r['rank'] for r in records)==list(range(NODE*8,NODE*8+8))
assert all([(c['group'],c['bs']) for c in r['cases']]==[('G0',32),('G0',64)] and all(c['correctness'] and c['bitwise_reference'] and c['max_diff']==0 and c['urma_rows']==c['expected_urma_rows'] for c in r['cases']) for r in records)
for package in PACKAGES:
 base=root/(package['label']+'-'+package['revision'][:7])
 assert (base/'revision.txt').read_text().strip()==package['revision']
 libs=list((base/'src/deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,want in package['source_hashes'].items():
  path=base/'src'/name
  if want is None:assert not path.exists()
  else:assert hashlib.sha256(path.read_bytes()).hexdigest()==want
compile(WORKER,'worker_slice.py','exec')
if digest!=NEW_HASH:
 (root/'worker_slice.before-signal-audit.py').write_bytes(old.read_bytes())
 temporary=root/'worker_slice.next.py';temporary.write_text(WORKER);temporary.replace(old)
prepared=json.loads((root/'prepared.json').read_text());prepared['worker_sha256']=NEW_HASH
(root/'prepared.json').write_text(json.dumps(prepared))
print(json.dumps(prepared))
'''

JUMP = r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nPACKAGES='+repr(PACKAGES)+'\nWORKER='+repr(WORKER)+'\nNEW_HASH='+repr(NEW_HASH)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=40)
 assert p.returncode==0,'WORKER_UPDATE_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps({'ready':len(nodes)==8,'npu_started':False,'nodes':nodes}))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args_path = parser.parse_args().args_file
    args = json.loads(Path(args_path).read_text())
    assert args['resume'] is True
    root, here = Path.cwd(), Path(__file__).resolve().parent
    driver = json.loads((root/'runs/combine-slice-run/1/execution/execution.json').read_text())
    assert driver['status'] == 'EXITED' and driver['exit_code'] == 1
    prior = json.loads((root/'combine-slice-full.json').read_text())
    assert prior['state'] == 'WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
    assert all(n['owned_remaining'] == 0 for n in prior['last_attempt']['workers'][-1]['nodes'])
    packages = json.loads((here/'packages.json').read_text())
    worker = (here/'worker.py').read_text()
    digest = hashlib.sha256(worker.encode()).hexdigest()
    code = 'PACKAGES='+repr(packages)+'\nWORKER='+repr(worker)+'\nNEW_HASH='+repr(digest)+'\nCPU='+repr(CPU)+'\n'+JUMP
    compile(code, 'slice-worker-update', 'exec')
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode())
        stream.seek(0)
        deployment = json.loads(run_jump(args, 'python3 -', input_file=stream, timeout=80))
    assert deployment['ready'] and all(n['worker_sha256'] == digest for n in deployment['nodes'])
    (root/'combine-slice-deploy-before-signal-audit.json').write_text((root/'combine-slice-deploy.json').read_text())
    (root/'combine-slice-deploy.json').write_text(json.dumps(deployment))
    (root/'combine-slice-worker-update.json').write_text(json.dumps(deployment))
    sys.path.insert(0, str(here))
    spec = importlib.util.spec_from_file_location('slice_resumed_runner', here/'run.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    sys.argv = [str(here/'run.py'), '--args-file', args_path]
    runner.main()


if __name__ == '__main__':
    main()
