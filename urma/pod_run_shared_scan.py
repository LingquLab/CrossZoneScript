"""复用共核单例二进制，空闲后重新测量108项比例扫描。"""
import argparse
import json
from pathlib import Path
import re

from pod_prepare_mem32_canary import single_case_controller
from pod_run_mem32_bulk import batch_controller
from pod_transport import PodTransport


def ratio_controller(text):
    text = single_case_controller(batch_controller(text))
    old = "assert expected==1 and suite=='dispatch','CANARY_MUST_SELECT_ONE_DISPATCH_CASE'"
    assert text.count(old) == 1
    text = text.replace(old, "assert expected==108 and suite=='dispatch','RATIO_SCAN_MUST_SELECT_108_CASES'")
    compile(text, 'shared-ratio-controller', 'exec')
    return text


INSPECT = r'''
import json,pathlib
home=pathlib.Path('/opt/tilexr-comm-nightly-86d5/shared-core-scan')
report=dict(scope='saved shared-core scan evidence only',npu_test_run=False)
for name in ('setup.json','admission.json','latest.json'):
 p=home/name
 if p.is_file():report[name]=json.loads(p.read_text())
lock=home/'watch.lock'
if lock.is_file():
 pid=lock.read_text().strip();report['watch_lock']=dict(pid_exists=pid.isdigit() and pathlib.Path('/proc',pid).exists())
p=home/'latest.json'
if p.is_file() and json.loads(p.read_text()).get('run_id'):
 run=json.loads(p.read_text())['run_id'];p=home/'state'/('dispatch-nightly-'+run)/'summary.json'
 if p.is_file():
  data=json.loads(p.read_text());report['progress']={k:data.get(k) for k in ('status','reason','cases_passed','cases_failed','cases_pending','npu_may_be_active')}
  clean=data.get('cleanup',[]);report['cleanup']=dict(nodes=len(clean),confirmed=len(clean)==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean))
  report['last_nodes']=[{k:n.get(k) for k in ('node','status','reason','current_case')} for b in data.get('attempts',[])[-1:] for n in b.get('nodes',[])]
  report['occupancy_evidence']=[]
  report['harvest_evidence']=[]
  for b in data.get('attempts',[])[-1:]:
   for n in b.get('nodes',[]):
    snap=n.get('occupancy_at_stop') or {};devices=snap.get('devices',[])
    if devices:
     foreign=[dict(device=d.get('device'),state=d.get('state'),own=d.get('own'),foreign=d.get('foreign'),processes=[{k:p.get(k) for k in ('pid','exists','program','task_tag','test_path','verified_task_exit','metadata_read') if k in p} for p in d.get('processes',[]) if not p.get('task_tag')][:2]) for d in devices if d.get('foreign') or d.get('state')=='unknown']
     report['occupancy_evidence'].append(dict(node=n['node'],updated_at=snap.get('updated_at'),foreign_devices=foreign[:4]))
   report['harvest_evidence']=[dict(node=n.get('node'),status=n.get('status'),passed=len(n.get('passed_cases',[])),failed=len(n.get('failed_cases',[])),common_environment_error=n.get('common_environment_error'),errors=n.get('errors',[])[:2]) for n in b.get('harvest',[])]
for p in (home/'logs').glob('*.log'):
 report[p.name]=[s[:220] for s in p.read_text(errors='replace').splitlines() if any(v in s for v in ('Error','Traceback','AssertionError'))][-6:]
print(json.dumps(report))
'''

INIT_INSPECT = r'''
import concurrent.futures,json,pathlib,re,sys
home=pathlib.Path('/opt/tilexr-comm-nightly-86d5/shared-core-scan')
cfg=json.loads((home/'cluster.json').read_text())
latest=json.loads((home/'latest.json').read_text());run=latest['run_id']
assert run=='pod94-shared-scan-20261210T021129Z-42c110','INSPECTED_RUN_CHANGED'
data=json.loads((home/'state'/('dispatch-nightly-'+run)/'summary.json').read_text())
assert data['status']=='BLOCKED' and data['npu_may_be_active'] is False
assert len(data['cleanup'])==8 and all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in data['cleanup'])
sys.path.insert(0,str(home/'controller'))
from pod_transport import PodTransport
transport=PodTransport(cfg,home/'transport')
records={r['node']:r for r in data['attempts'][-1]['nodes']}
def read(node):
 root=pathlib.Path(records[node]['output'])
 allowed=pathlib.Path(cfg['root_prefix'])/cfg['revision'][:12]/'results/watch'/run
 assert root.is_relative_to(allowed),'UNEXPECTED_LOG_ROOT'
 qps=data['cases'][data['attempts'][-1]['cases'][0]]['qps']
 assert re.fullmatch(r'\d+:\d+',qps),'UNEXPECTED_QP_GROUP'
 root=root/'batches'/('qp'+qps.replace(':','_'))
 body=r"""import json,pathlib,re
root=pathlib.Path(ROOT);rows=[]
for rank in RANKS:
 p=root/('rank'+str(rank)+'.log');row=dict(rank=rank,exists=p.is_file())
 if p.is_file():
  size=p.stat().st_size
  with p.open('rb') as f:
   f.seek(max(0,size-262144));text=f.read().decode('utf-8','replace')
  row.update(bytes=size,case_begins=text.count('URMA_DISPATCH_CASE_BEGIN'),batch_end='URMA_DISPATCH_BATCH_END' in text,
   errors=[s[:240] for s in text.splitlines() if re.search(r'\bERROR\b|\bFAIL\b',s)][:8])
 rows.append(row)
print(json.dumps(dict(node=NODE,status='OBSERVED',npu_test_run=False,logs=rows)))
"""
 fields=dict(ROOT=str(root),RANKS=[node*8,node*8+1],NODE=node)
 return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+body,40,'read-shared-init')
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,(0,4)))
print(json.dumps(dict(scope='saved initialization logs only',run_id=run,npu_test_run=False,nodes=rows)))
'''


def main(args):
    work = Path.cwd() / 'shared-core-scan'
    work.mkdir(exist_ok=True)
    transport = PodTransport(args, work)
    if args.get('inspect_init'):
        print(json.dumps(transport.call(0, INIT_INSPECT, 75, 'read-shared-init-evidence')))
        return 0
    if args.get('inspect'):
        report = dict(scope='saved scan state and green-local continuation errors only', npu_test_run=False)
        report['current'] = transport.call(0, INSPECT, 60, 'read-shared-scan')
        report['continuation_errors'] = []
        for name in ('0-watch-prepared-shared-scan.log', '0-run-shared-scan.log'):
            path = work / name
            if path.is_file():
                # 只返回错误类型和断言标签，不导出传输原文或命令参数。
                tags = []
                for line in path.read_text(errors='replace').splitlines():
                    match = re.fullmatch(r'(AssertionError|RuntimeError|KeyError|FileNotFoundError|TypeError)(?:: ([A-Z][A-Z0-9_]{1,100}))?', line.strip())
                    if match:
                        tags.append(match.group(0))
                report['continuation_errors'].append(dict(file=name, bytes=path.stat().st_size, tags=tags[-6:]))
        print(json.dumps(report))
        return 0
    if args.get('watch_only'):
        watch = dict(watch_only=True)
        if args.get('stable_idle_seconds') is not None:
            assert args['stable_idle_seconds'] in (60, 180, 300)
            watch['stable_idle_seconds'] = args['stable_idle_seconds']
        if args.get('inspected_init_abort_run'):
            assert args['inspected_init_abort_run'] == 'pod94-shared-scan-20261210T021129Z-42c110'
            watch['inspected_init_abort_run'] = args['inspected_init_abort_run']
        if args.get('resume_after_foreign_run'):
            assert re.fullmatch(r'pod94-shared-scan-[A-Za-z0-9-]{1,48}', args['resume_after_foreign_run'])
            watch['resume_after_foreign_run'] = args['resume_after_foreign_run']
        source = 'CONFIG=' + repr(watch) + '\n' + Path(__file__).with_name('shared_scan_remote.py').read_text()
        row = transport.call(0, source, 2200, 'watch-prepared-shared-scan')
        (work / 'summary.json').write_text(json.dumps(row, indent=2))
        print(json.dumps(row))
        return 0 if row.get('transport_exit') == 0 and row.get('status') in ('PASS', 'WAITING_IDLE_WINDOW_ENDED', 'STOP_REQUESTED') else 2
    assert re.fullmatch('[0-9a-f]{40}', args['controller_revision'])
    selected = [c for c in json.loads(Path(__file__).with_name('nightly_cases.json').read_text())['cases'] if c['phase'] == 'ratio']
    assert len(selected) == 108 and len({c['name'] for c in selected}) == 108
    assert all(c['world'] == 64 and c['six'] == 16 and c['two'] == 8 for c in selected)
    names = ('pod_transport.py', 'native_ssh_probe.py', 'pod_ssh_auth.py', 'nightly_records.py',
             'remote_dispatch_control.py', 'pod_run_grouped_nightly.py', 'shared_scan_remote.py')
    files = {n: Path(__file__).with_name(n).read_text() for n in names}
    files['pod_run_grouped_nightly.py'] = ratio_controller(files['pod_run_grouped_nightly.py'])
    old = "code=bench.run_dispatch_batches(args,matrix,(args.build/'urma_bench').resolve(),"
    assert files['remote_dispatch_control.py'].count(old) == 1
    files['remote_dispatch_control.py'] = files['remote_dispatch_control.py'].replace(old, old.replace('urma_bench', 'python3'))
    config = dict(controller_revision=args['controller_revision'], selected_case_names=[c['name'] for c in selected])
    source = 'FILES=' + repr(files) + '\nCONFIG=' + repr(config) + '\n' + files['shared_scan_remote.py']
    row = transport.call(0, source, 2200, 'run-shared-scan')
    (work / 'summary.json').write_text(json.dumps(row, indent=2))
    print(json.dumps(row))
    return 0 if row.get('transport_exit') == 0 and row.get('status') in ('PASS', 'WAITING_IDLE_WINDOW_ENDED', 'STOP_REQUESTED') else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
