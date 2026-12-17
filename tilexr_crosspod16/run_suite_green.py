"""从已准备节点中选择当前空闲组合，串行运行六组场景并保存可恢复的逐组记录。"""
import argparse
import base64
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import time

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text())
assert args.get('execute') is True, 'Suite execution requires explicit authorization'
budget = int(args.get('budget_seconds', 1800))
assert 300 <= budget <= 2700
prepared = json.loads((Path(BASE) / 'prepared-v1.json').read_text(encoding='utf-8'))
assert prepared['revision'] == REVISION and prepared['phase'] == 'PREPARED_NOT_RUN'
directory = Path(BASE) / 'suite-crosspod16-v1'
directory.mkdir(exist_ok=True)
checkpoint = directory / 'state.json'
if checkpoint.exists():
    suite = json.loads(checkpoint.read_text(encoding='utf-8'))
    assert suite['revision'] == REVISION
    assert suite['phase'] in ('WAITING_IDLE_WINDOW_ENDED', 'FINISHED'), 'Inspect the existing active/failed suite before resuming'
else:
    suite = dict(revision=REVISION, phase='SELECTING_IDLE_NODES', started=time.time(), npu_started=False,
                 cases=[dict(name=p['name'], world=p['world'], status='PENDING', attempts=[]) for p in prepared['plans']])


def save():
    temporary = checkpoint.with_suffix('.tmp')
    temporary.write_text(json.dumps(suite, indent=2), encoding='utf-8')
    temporary.replace(checkpoint)


source = (folder.parent / 'tilexr_mte3_pods/inventory_node.py').read_text()
source = source.split("p=subprocess.run(['docker','ps'")[0]
source = source.replace("'pod0' if suffix<=64", "'pod3' if suffix<=64")
source += '\nprint(json.dumps(row))\n'
compile(source, 'suite_occupancy_node', 'exec')
probe64 = base64.b64encode(source.encode()).decode()


def select(pending):
    candidates = [{key: plan[key] for key in ('name', 'candidate_node_sets', 'comparison_group')} for plan in prepared['plans'] if plan['name'] in pending]
    for candidate in candidates:
        paired_names = {plan['name'] for plan in prepared['plans'] if plan['comparison_group'] == candidate['comparison_group']}
        candidate['required_hosts'] = next((case['result']['selected'] for case in suite['cases'] if case['status'] == 'PASS' and case['name'] in paired_names), None)
        case = next(row for row in suite['cases'] if row['name'] == candidate['name'])
        candidate['previously_contended_hosts'] = sorted({host for attempt in case['attempts']
            if attempt.get('phase') == 'EXTERNAL_OCCUPANCY_OR_UNKNOWN' for host in attempt.get('hosts', [])})
    remote = '''import datetime,json,shlex,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
active=Path(__ROOT__+'-active.lock')
if active.exists():
 print(json.dumps(dict(blocked=True,reason='ACTIVE_DEPLOYMENT_LOCK',active=json.loads(active.read_text()))));raise SystemExit(0)
probe64=__PROBE64__
def inspect(suffix):
 try:
  code='import base64;exec(base64.b64decode('+repr(probe64)+'))'
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p','2222' if suffix==53 else '22','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=35)
  assert p.returncode==0
  return json.loads(p.stdout)
 except (AssertionError,ValueError,OSError,subprocess.TimeoutExpired):
  return dict(host='7.248.102.'+str(suffix),occupancy='unknown')
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(inspect,range(53,69)))
idle={row['host'] for row in rows if row['occupancy']=='idle'}
result=dict(blocked=False,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),occupancy=[dict(host=row['host'],occupancy=row['occupancy']) for row in rows],selected=None)
for plan in __CANDIDATES__:
 avoid=set(plan.get('previously_contended_hosts',[]))
 choices=sorted(enumerate(plan['candidate_node_sets']),key=lambda item:sum(node['host'] in avoid for node in item[1]))
 for choice,nodes in choices:
  if plan.get('required_hosts') and [node['host'] for node in nodes] != plan['required_hosts']:continue
  if all(node['host'] in idle for node in nodes):
   result['selected']=dict(name=plan['name'],choice=choice,hosts=[node['host'] for node in nodes]);break
 if result['selected'] is not None:break
print(json.dumps(result))
'''.replace('__ROOT__', repr(prepared['root'])).replace('__PROBE64__', repr(probe64)).replace('__CANDIDATES__', repr(candidates))
    compile(remote, 'suite_select_jump', 'exec')
    for attempt in range(2):
        try:
            return json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=100))
        except RuntimeError:
            # 此处只重试只读选卡；包含启动操作的 controller 调用不在这里重试。
            if attempt:
                raise
            suite['selection_read_reconnections'] = suite.get('selection_read_reconnections', 0) + 1
            save()
            time.sleep(5)


deadline = time.monotonic() + budget
suite['phase'] = 'SELECTING_IDLE_NODES'
suite.pop('active_case', None)
suite.pop('selected_hosts', None)
save()
try:
    while time.monotonic() < deadline:
        pending = [case['name'] for case in suite['cases'] if case['status'] == 'PENDING']
        if not pending:
            suite['phase'] = 'FINISHED'
            break
        selection = select(pending)
        suite['selection'] = selection
        if selection['blocked']:
            suite['phase'] = 'BLOCKED_ACTIVE_DEPLOYMENT'
            break
        selected = selection['selected']
        if selected is None:
            suite['phase'] = 'WAITING_IDLE'
            save()
            time.sleep(min(15, max(0, deadline - time.monotonic())))
            continue
        if deadline - time.monotonic() < 750:
            suite['phase'] = 'WAITING_IDLE_WINDOW_ENDED'
            break
        case = next(row for row in suite['cases'] if row['name'] == selected['name'])
        plan = next(row for row in prepared['plans'] if row['name'] == selected['name'])
        attempt_number = len(case['attempts']) + 1
        suite.update(phase='RUNNING', active_case=case['name'], selected_hosts=selected['hosts'])
        case['status'] = 'RUNNING'
        request = dict(execute=True, scenario=case['name'], choice=selected['choice'], monitoring_seconds=120)
        request_path = directory / (case['name'] + '-attempt%d.json' % attempt_number)
        request_path.write_text(json.dumps(request), encoding='utf-8')
        case['attempts'].append(dict(started=time.time(), request=str(request_path), hosts=selected['hosts'], phase='RUNNING'))
        save()
        capture = io.StringIO()
        original_argv = sys.argv[:]
        try:
            sys.argv = [str(folder / 'run_one_green.py'), '--args-file', str(request_path)]
            with contextlib.redirect_stdout(capture):
                try:
                    runpy.run_path(str(folder / 'run_one_green.py'), run_name='__main__')
                except SystemExit:
                    pass
        finally:
            sys.argv = original_argv
        text = capture.getvalue()
        (directory / (case['name'] + '-attempt%d.stdout.log' % attempt_number)).write_text(text, encoding='utf-8')
        record = json.loads(text.splitlines()[-1])
        attempt = case['attempts'][-1]
        attempt.update(ended=time.time(), phase=record['phase'], npu_started=record.get('npu_started', False),
                       status=record.get('status', 'NOT_RUN'), evidence_saved=record.get('evidence_saved'))
        suite['npu_started'] = suite['npu_started'] or record.get('npu_started', False)
        case['result'] = record
        if record.get('status') == 'PASS':
            assert len(record['cleanup']) == len(plan['nodes']) and all(row['owned_remaining'] == 0 for row in record['cleanup'])
            case['status'] = 'PASS'
        elif not record.get('npu_started') and record['phase'] == 'WAITING_IDLE_WINDOW_ENDED':
            case['status'] = 'PENDING'
        else:
            case['status'] = 'NOT_PASS'
            suite['phase'] = 'STOPPED_AFTER_FAILURE'
            save()
            break
        suite['phase'] = 'SELECTING_IDLE_NODES'
        suite.pop('active_case', None)
        suite.pop('selected_hosts', None)
        save()
    else:
        suite['phase'] = 'WAITING_IDLE_WINDOW_ENDED'
except Exception as exc:
    suite.update(phase='CONTROL_OR_RESULT_RECOVERY_REQUIRED', error_type=type(exc).__name__, error=str(exc)[:350])
    # 保留 RUNNING 记录，先检查实际 controller 与归属进程，绝不重放未知副作用。
finally:
    suite['updated_at'] = time.time()
    suite['passed'] = sum(row['status'] == 'PASS' for row in suite['cases'])
    suite['pending'] = [row['name'] for row in suite['cases'] if row['status'] == 'PENDING']
    save()
summary = dict(phase=suite['phase'], revision=REVISION, npu_started=suite['npu_started'], passed=suite['passed'],
               pending=suite['pending'], unavailable_scenarios=prepared.get('unavailable_scenarios',[]),
               coverage_complete=not prepared.get('unavailable_scenarios'), evidence_saved=str(checkpoint), cases=[])
for key in ('error_type', 'error'):
    if key in suite:
        summary[key] = suite[key]
for case in suite['cases']:
    record = case.get('result', {})
    summary['cases'].append(dict(name=case['name'], world=case['world'], status=case['status'],
                                selected=record.get('selected', []), phase=record.get('phase'),
                                ranks_verified=record.get('ranks_verified', 0),
                                address_alignment_verified=record.get('address_alignment_verified', False),
                                cases=[{key: row[key] for key in ('peer','mean_us','p50_us','p95_us','bytes','samples','iterations','min_us','max_us','mean_batch_us','cycles_per_second','mte3_wait_mean_us','pipe_all_mean_us') if key in row} for row in record.get('cases', [])],
                                cleanup=[dict(owned_remaining=row.get('owned_remaining')) for row in record.get('cleanup', [])],
                                performance_contended=record.get('performance_contended', False),
                                validation_errors=record.get('validation_errors', []), evidence_saved=record.get('evidence_saved')))
summary_text = json.dumps(summary)
assert len(summary_text.encode('utf-8')) < 12000, 'Read saved compact evidence instead of exporting oversized output'
print(summary_text)
if suite['phase'] not in ('FINISHED', 'WAITING_IDLE_WINDOW_ENDED'):
    print(json.dumps(dict(phase=suite['phase'], active_case=suite.get('active_case'),
                          error_type=suite.get('error_type'), error=suite.get('error'),
                          evidence_saved=str(checkpoint))), file=sys.stderr)
raise SystemExit(0 if suite['phase'] in ('FINISHED', 'WAITING_IDLE_WINDOW_ENDED') else 1)
