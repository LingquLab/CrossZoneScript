"""Verify prepared artifacts, wait at most 120 seconds, and launch immediately."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import re
import sys
import uuid
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy

VERIFY = r'''from pathlib import Path
import hashlib, json
root = Path(destination)
record = json.loads((root/'.combine-deployment.json').read_text())
assert record['commit'] == revision
for name, expected in record['files'].items():
    path = root/name
    assert path.is_file() and not path.is_symlink()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected
for name, expected in artifacts.items():
    path = root/'.build/pooled_combine'/name
    assert path.is_file() and not path.is_symlink()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected
print('CZD_EP16_PREPARED '+json.dumps({'host':host,'status':'PASS','source_verified':True,'binaries_verified':True}))
'''

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    if not re.fullmatch('[a-f0-9]{40}', revision):
        raise RuntimeError('INVALID_REVISION')
    previous = json.loads(Path('combine-ep16-correctness-summary.json').read_text(encoding='utf-8'))
    assert previous['commit'] == revision and not previous['npu_launched']
    builds = previous['builds']
    assert len(builds) == 2 and all(x['status'] == 'PASS' for x in builds)
    destination = '/home/cyj/DeepGEMM-Ascend-combine-'+revision[:12]
    result = {'commit': revision, 'world': 16, 'case': previous['case'], 'builds': builds,
              'status': 'BLOCKED', 'npu_launched': False}
    def verify(item):
        artifacts = {name:item[name]['sha256'] for name in ['combine.o','combine_distributed_host']}
        code = ('host='+repr(item['host'])+'\nrevision='+repr(revision)+'\ndestination='+repr(destination)
                +'\nartifacts='+repr(artifacts)+'\n'+VERIFY)
        return runner.remote_program(item['host'], code, 'CZD_EP16_PREPARED ', 40)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['prepared'] = list(pool.map(verify, builds))
    if not all(x.get('status') == 'PASS' for x in result['prepared']):
        result['reason'] = 'PREPARED_ARTIFACT_CHECK_FAILED'
        return runner.emit(result)
    with ThreadPoolExecutor(max_workers=2) as pool:
        states = list(pool.map(occupancy.wait_host, deploy.HOSTS))
    result['occupancy'] = states
    if not all(x.get('safe_to_use') for x in states):
        result['reason'] = 'DEVICES_REMAIN_OCCUPIED'
        result['builds'] = []
        return runner.emit(result)
    run_name = 'combine-ep16-correctness-'+revision[:12]+'-'+uuid.uuid4().hex[:12]
    def run(item):
        node, host = item
        code = ('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(revision)
                +'\ndestination='+repr(destination)+'\nrun_name='+repr(run_name)+'\n'+runner.RUN)
        return runner.remote_program(host, code, 'CZD_EP16_NODE ', 250)
    result['npu_launched'] = True
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['nodes'] = list(pool.map(run, enumerate(deploy.HOSTS)))
    result['occupancy'] = [{'host':item['host'],'status':item['status'],'wait':item['wait']} for item in states]
    result['status'] = 'PASS' if all(x.get('status') == 'PASS' for x in result['nodes']) else 'FAIL'
    return runner.emit(result)

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}), file=sys.stderr)
        sys.exit(1)
