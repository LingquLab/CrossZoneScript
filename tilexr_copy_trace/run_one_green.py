"""仅供后续恢复测试时显式调用；默认输出计划，不申请设备或运行任何 benchmark。"""
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import uuid

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION, launch_preview, render

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
prepared = json.loads((Path(BASE) / 'prepared-v1.json').read_text(encoding='utf-8'))
assert prepared['revision'] == REVISION and prepared['phase'] == 'PREPARED_NOT_RUN'
if args.get('execute') is not True:
    print(json.dumps(dict(phase='PREPARED_NOT_RUN', npu_started=False, revision=REVISION,
                          scenarios=[dict(name=p['name'], world=p['world'],
                                          choices=len(p['candidate_node_sets'])) for p in prepared['plans']])))
    raise SystemExit(0)

sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

plan = next(p for p in prepared['plans'] if p['name'] == args['scenario'])
choice = int(args.get('choice', 0))
assert 0 <= choice < len(plan['candidate_node_sets'])
config = dict(plan)
config['nodes'] = plan['candidate_node_sets'][choice]
config['master'] = config['nodes'][0]['host']
config['execution_authorized'] = True
if 'monitoring_seconds' in args:
    seconds = int(args['monitoring_seconds'])
    assert config['idle_required_seconds'] + 30 <= seconds <= 900
    config['monitoring_seconds'] = seconds
config['name'] += '-' + uuid.uuid4().hex[:8]
config['run_id'] = 'tilexr-4abdd6b8-' + config['name']
config['launch_preview'] = launch_preview(config)
output = Path(BASE) / config['name']
output.mkdir(exist_ok=False)
(output / 'config.json').write_text(json.dumps(config, indent=2), encoding='utf-8')
controller = render(config, folder)
(output / 'controller.py').write_text(controller, encoding='utf-8')
record = json.loads(run_jump('python3 -', input_data=controller.encode(), timeout=1700))
(output / 'run.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
if record.get('npu_started'):
    assert len(record.get('cleanup', [])) == len(config['nodes'])
    assert all(r.get('owned_remaining') == 0 for r in record['cleanup']), 'Cleanup must be confirmed before collection'
    collect = '''import base64,json,shlex,subprocess
nodes=__NODES__
rows=[]
for index,node in enumerate(nodes):
 command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',__ROOT__,__NAME__])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,timeout=45)
 assert p.returncode==0 and 0<len(p.stdout)<16*1024*1024,'Result archive retrieval failed'
 rows.append(dict(node=index,archive=base64.b64encode(p.stdout).decode()))
print(json.dumps(rows))
'''.replace('__NODES__', repr(config['nodes'])).replace('__ROOT__', repr(config['root'])).replace('__NAME__', repr(config['name']))
    compile(collect, 'collect_results', 'exec')
    archives = json.loads(run_jump('python3 -', input_data=collect.encode(), timeout=120))
    record['archives'] = []
    for row in archives:
        data = base64.b64decode(row['archive'])
        path = output / ('node%d.tgz' % row['node'])
        path.write_bytes(data)
        record['archives'].append(dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
if record.get('status')=='PASS':
    import tarfile
    import tempfile
    namespace={'__name__':'tilexr_copy_trace_exporter'}
    exec(compile(base64.b64decode(config['exporter64']).decode(),'export_copy_trace.py','exec'),namespace)
    with tempfile.TemporaryDirectory(prefix='tilexr-copy-trace-export-') as temp:
        logs=[]
        for archive in record['archives']:
            with tarfile.open(archive['path'],'r:gz') as handle:
                for member in handle.getmembers():
                    name=Path(member.name).name
                    if not member.isfile() or not name.startswith('rank') or not name.endswith('.log'):continue
                    assert name not in {p.name for p in logs}, 'Duplicate rank log'
                    path=Path(temp)/name
                    path.write_bytes(handle.extractfile(member).read())
                    logs.append(path)
        assert len(logs)==16
        rows,summary,trace=namespace['convert'](logs)
    prefix=output/'copy-trace'
    paths=[Path(str(prefix)+suffix) for suffix in ('.csv','.summary.json','.perfetto.json')]
    assert not any(p.exists() for p in paths)
    with paths[0].open('x',newline='',encoding='utf-8') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    for path,value in zip(paths[1:],(summary,trace)):
        path.write_text(json.dumps(value,indent=2),encoding='utf-8')
    record['trace_exports']=[dict(path=str(p),bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths]
record['evidence_saved'] = str(output / 'run.json')
(output / 'run.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
print(json.dumps(record))
raise SystemExit(0 if record.get('status') == 'PASS' or not record.get('npu_started') and record.get('phase') == 'WAITING_IDLE_WINDOW_ENDED' else 1)
