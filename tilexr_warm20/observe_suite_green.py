"""读取六组测试的既有 checkpoint 与当前 controller，不启动新测试或清理进程。"""
import json
import datetime
from pathlib import Path
import sys
import time

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION, ROOT
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
assert path.is_file(), 'Suite checkpoint is not present'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
result = dict(read_only=True, new_benchmark_started=False, revision=REVISION,
              checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
              suite_phase=suite['phase'], checkpoint_age_seconds=round(time.time() - path.stat().st_mtime, 1),
              cases=[dict(name=c['name'], status=c['status'], world=c['world'],
                          attempts=len(c['attempts']), hosts=c['attempts'][-1]['hosts'] if c['attempts'] else [],
                          phase=c.get('result', {}).get('phase')) for c in suite['cases']])
if suite.get('selection'):
    result['last_selection'] = {key: suite['selection'][key] for key in ('checked_at', 'occupancy', 'selected', 'blocked') if key in suite['selection']}
active = next((c for c in suite['cases'] if c['status'] == 'RUNNING'), None)
if active:
    matches = sorted(Path(BASE).glob(active['name'] + '-*/config.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    if matches and matches[0].stat().st_mtime >= active['attempts'][-1]['started'] - 2:
        config = json.loads(matches[0].read_text(encoding='utf-8'))
        assert config['root'] == ROOT and config['revision'] == REVISION
        code = '''import json,time
from pathlib import Path
root=Path('/dev/shm')/('tilexr-native-controller-'+__NAME__)
p=root/'status.json'
r=json.loads(p.read_text()) if p.is_file() else dict(phase='NO_CONTROLLER_CHECKPOINT')
keep=['phase','status','npu_started','selected','idle_required_seconds','ranks_verified','performance_contended']
out={k:r[k] for k in keep if k in r}
out['checkpoint_age_seconds']=round(time.time()-p.stat().st_mtime,1) if p.is_file() else None
out['states']=[dict(status=s.get('status'),exit=s.get('exit'),ready_ranks=len(s.get('ready',[])),closed_ranks=len(s.get('closed',[])),measured_samples=sum(s.get('sample_counts',{}).values()),error_count=len(s.get('errors',[]))) for s in r.get('states',[])]
print(json.dumps(out))
'''.replace('__NAME__', repr(config['name']))
        try:
            result['controller'] = json.loads(run_jump('python3 -', input_data=code.encode(), timeout=40))
        except Exception as exc:
            result['controller'] = dict(query_status='UNAVAILABLE', error_type=type(exc).__name__, error=str(exc)[:180])
result['evidence_saved'] = str(path)
text = json.dumps(result, separators=(',', ':'))
assert len(text.encode()) < 5000
print(text)
