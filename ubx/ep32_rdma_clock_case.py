"""Run/read one clock-aligned case; retain detailed timing, models and traces green-local."""
import argparse
import concurrent.futures
from decimal import Decimal
import json
import math
import os
import pathlib
import statistics
import subprocess
import traceback

from ssh_login import is_selected_green, ssh_options
from ep32_run_bounded_phase import REVISION

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
bs, read_only = args['bs'], args.get('read',False)
assert type(bs) is int and bs in (32,64,128) and type(read_only) is bool
recover = args.get('recover',False)
assert type(recover) is bool
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
plan = globals().get('PERFORMANCE_PLAN')
if plan is None:
    plan = json.loads(pathlib.Path('ep32-rdma-clock-plan-'+REVISION[:12]+'.json').read_text())
    assert plan['revision'] == REVISION
else:
    REVISION = plan['revision']
ROOT = plan['root']
PREFIX = globals().get('PERFORMANCE_PREFIX','ep32-rdma-clock-'+REVISION[:12]+'-bs')
HOSTS = ['90.90.93.86','90.90.93.83']
receipt = pathlib.Path(PREFIX+str(bs)+'-receipt.json')
if read_only:
    data = json.loads(receipt.read_text())
    print(json.dumps(data,separators=(',',':')))
    raise SystemExit(0)
log = receipt.with_suffix('.log')


def run(index):
    cfg = {'variant':'migration','root':ROOT,'build':ROOT+'/build/experiments/ubx_dispatch',
           'runner':ROOT+'/source/experiments/ubx_dispatch/tests/hardware/run_dispatch_node.py',
           'revision':REVISION,'kernel_sha256':plan['kernel_sha256'],'index':index,'coordinator':HOSTS[0],
           'bs':bs,'label':plan['cases'][str(bs)]['label']+'-host'+str(index),
           'port':plan['cases'][str(bs)]['port'],'nics':['hrn5_'+str(device//2) for device in range(16)],
           'read_only':recover}
    config = pathlib.Path(PREFIX+str(bs)+'-host'+str(index)+'.json')
    config.write_text(json.dumps(cfg))
    entry = pathlib.Path(__file__).with_name('ep32_remote_rdma_clock_perf.py')
    for local,remote_name in ((entry,'run_rdma_clock_perf.py'),(config,'rdma_clock_case.json')):
        source = pathlib.Path(os.path.relpath(local.resolve(),pathlib.Path.cwd())).as_posix()
        p = subprocess.run(['scp',*ssh_options(),source,'root@'+HOSTS[index]+':'+ROOT+'/'+remote_name],capture_output=True,timeout=45)
        assert p.returncode == 0, 'Clock helper transfer failed'
    shell = '''set -e
task_root="$1"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export LD_LIBRARY_PATH="$task_root/build/experiments/ubx_dispatch:${LD_LIBRARY_PATH:-}"
export TILEXR_RDMA_GID_INDEX="$2"
exec python3 "$task_root/run_rdma_clock_perf.py" "$task_root/rdma_clock_case.json"
'''
    p = subprocess.run(['ssh',*ssh_options(),'root@'+HOSTS[index],'bash','-s','--',ROOT,str([1,2][index])],
                       input=shell.encode(),capture_output=True,timeout=760)
    pathlib.Path(PREFIX+str(bs)+'-host'+str(index)+'-ssh.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Read saved clock controller/calibration evidence on '+HOSTS[index]
    return json.loads(p.stdout.decode().splitlines()[-1])


def stats(values):
    assert values and all(math.isfinite(value) for value in values)
    ordered = sorted(values)
    def percentile(q):
        at=(len(ordered)-1)*q;lo=int(at)
        return ordered[lo]+(ordered[min(lo+1,len(ordered)-1)]-ordered[lo])*(at-lo)
    return {key:round(value,3) for key,value in {'mean_us':statistics.mean(values),'p50_us':percentile(.5),
            'p95_us':percentile(.95),'min_us':min(values),'max_us':max(values),'stddev_us':statistics.pstdev(values)}.items()}


with log.open('x',encoding='utf-8') as evidence:
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(run,index) for index in range(2)]
            hosts=[future.result() for future in futures]
        assert all(h['passed'] and h['revision']==REVISION and h['clock_aligned'] and h['capture_view'] is False for h in hosts)
        assert hosts[0]['artifacts']==hosts[1]['artifacts']==plan['artifacts']
        assert len({h['route_sha256'] for h in hosts})==1
        spans,cores,spreads,events,lags=[],[],[],[],[]
        for round_index in range(40):
            rows=sum([host['rounds'][str(round_index)] for host in hosts],[])
            assert sorted(row['rank'] for row in rows)==list(range(32)) and len({row['target'] for row in rows})==1
            if round_index<10:continue
            starts=[Decimal(row['start']) for row in rows];ends=[Decimal(row['end']) for row in rows]
            spans.append(float((max(ends)-min(starts))/1000));spreads.append(float((max(starts)-min(starts))/1000))
            cores.append(max(row['core_max_us'] for row in rows));events.append(max(row['event_us'] for row in rows))
            lags.extend(row['entry_lag_us'] for row in rows)
        result={'revision':REVISION,'bs':bs,'passed':True,'ranks':32,'warmup':10,'measured':30,'profile_mode':'full',
                'clock_aligned':True,'core_samples':32*56*30,'aligned_global_span':stats(spans),
                'max_core_duration':stats(cores),'rank_entry_spread':stats(spreads),'max_rank_event_duration':stats(events),
                'entry_lag':stats(lags),'trace_count':sum(len(h['traces']) for h in hosts),
                'outputs':[h['output'] for h in hosts],'route_sha256':hosts[0]['route_sha256'],
                'clock_sdk':plan['clock_sdk'],'kernel_sha256':plan['kernel_sha256']}
        pathlib.Path(PREFIX+str(bs)+'-full-summary.json').write_text(json.dumps(result))
        compact={'revision':REVISION[:12],'bs':bs,'passed':True,'clock_aligned':True,'rounds':30,
                 'span_us':result['aligned_global_span'],'entry_spread_mean_us':result['rank_entry_spread']['mean_us'],
                 'event_mean_us':result['max_rank_event_duration']['mean_us'],'traces':result['trace_count']}
        evidence.write(json.dumps(result))
    except BaseException as error:
        traceback.print_exc(file=evidence)
        compact={'revision':REVISION[:12],'bs':bs,'passed':False,'error':type(error).__name__}
receipt.write_text(json.dumps(compact))
output=json.dumps(compact,separators=(',',':'));assert len(output.encode())<=500
print(output)
raise SystemExit(0 if compact['passed'] else 1)
