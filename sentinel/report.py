"""只读汇总验证目录、配对性能和当前设备占用，原始日志留在验证环境。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
key = Path(args['key'])
assert key.is_file()
remote = r'''import hashlib,json,re,statistics,subprocess,sys
from pathlib import Path
root=Path(sys.argv[1]).resolve()
manifest=json.loads((root/'manifest.json').read_text())
assert manifest['root']==str(root)
state_path=root/'results/state.json'
state=json.loads(state_path.read_text()) if state_path.exists() else {}
for value in manifest['files'].values():
    assert hashlib.sha256(Path(value['kernel']).read_bytes()).hexdigest()==value['kernel_sha256']
samples={}
for label,point in state.items():
    if point.get('kind')!='perf' or point['status']!='passed':
        continue
    report=json.loads((root/'results'/label/'unitest/result.json').read_text())
    m=report['measurement']
    assert report['status']=='passed' and m['method']=='acl_event'
    assert (m['warmup'],m['iterations'],m['batches'])==(30,300,3)
    assert len(report['event_batches'])==3
    assert all(len(batch['validate'])==8 and all(rank['status']=='passed' for rank in batch['validate'].values()) for batch in report['event_batches'])
    ranks={rank:[batch['acl_event_average_us'] for batch in value['batches']] for rank,value in m['per_rank'].items()}
    assert set(ranks)==set(map(str,range(8))) and all(len(values)==3 for values in ranks.values())
    samples[label]={'rank0_us':m['per_rank']['0']['batch_average_summary']['mean_us'],
                    'rank0_batches_us':ranks['0'],'per_rank_batches_us':ranks,
                    'cross_rank':m['rank_median_batch_average_us']}
table=[]
for case in ('alltoall_mem_sentinel','alltoall_mem_sentinel_32k','alltoall_mem_sentinel_32k_tail'):
    baseline=[samples.get(f'perf-{i}-{case}-baseline') for i in range(3)]
    candidate=[samples.get(f'perf-{i}-{case}-candidate') for i in range(3)]
    if not all(baseline+candidate):
        continue
    old=[value['rank0_us'] for value in baseline]
    new=[value['rank0_us'] for value in candidate]
    ratios=[a/b for a,b in zip(old,new)]
    table.append({'case':case,'independent_pairs':3,'batches_per_run':3,
                  'baseline_median_us':statistics.median(old),'candidate_median_us':statistics.median(new),
                  'baseline_range_us':[min(old),max(old)],'candidate_range_us':[min(new),max(new)],
                  'paired_speedup_median':statistics.median(ratios),'paired_speedup_range':[min(ratios),max(ratios)]})
probe=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
present={int(x) for x in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950',probe.stdout,re.M)}
idle={int(x) for x in re.findall(r'No running processes found in NPU (\d+)\b',probe.stdout)}
processes=subprocess.check_output(['ps','-eo','pid=,args='],text=True,timeout=5)
runner=str(root/'validate.py')
active=[int(row.split(None,1)[0]) for row in processes.splitlines() if runner in row]
metadata={}
cache=(root/'candidate-build/CMakeCache.txt').read_text()
home=re.search(r'^ASCEND_HOME_PATH:[^=]*=(.*)$',cache,re.M)
if home:
    toolkit=Path(home[1]).resolve()
    metadata['toolkit_root']=str(toolkit)
    for path in (toolkit/'version.info',toolkit/'aarch64-linux/ascend_toolkit_install.info'):
        if path.is_file():
            metadata[path.name]=[line for line in path.read_text(errors='replace').splitlines() if re.match(r'(?i)^(version|runtime_version|compiler_version|cann_version)\s*=',line)][:8]
print(json.dumps({'candidate':manifest['candidate_revision'],'baseline':manifest['baseline_revision'],
                  'root':str(root),'completed_points':len(state),'results':state,'perf_samples':samples,
                  'paired_table':table,'metadata':metadata,'active_validation_pids':active,
                  'idle_devices':sorted(idle) if probe.returncode==0 and present==set(range(8)) else [],
                  'device_visibility':'confirmed' if probe.returncode==0 and present==set(range(8)) else 'unknown'}))
'''
command = [shutil.which('ssh'), '-n', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
           '-o', 'ConnectTimeout=12', '-i', str(key), '-p', str(args['port']),
           args['user'] + '@' + args['host'],
           'python3 -c ' + shlex.quote(remote) + ' ' + shlex.quote(args['root'])]
result = subprocess.run(command, capture_output=True, timeout=45)
if result.returncode:
    print('Read-only Sentinel report failed with exit ' + str(result.returncode), file=sys.stderr)
    raise SystemExit(1)
summary = json.loads(result.stdout.decode('utf-8').splitlines()[-1])
print(json.dumps(summary))
