"""保留被中断的 BS256 记录，空闲时续跑尚未完成的配置。"""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys

import collect
import suite

STAGE = Path('D:/1-code/261209_mega/sentinel32-compare')
OPTS = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=8']
ARCHIVE = r'''import datetime,json,os,pathlib,re
root=pathlib.Path('/home/cyj/combine32-compare')
assert re.fullmatch(r'pr3-32p-bs(64|128|256)-matrix01-(perf|profile)-(mte|urma)',settings['case'])
assert settings['iteration']==21
case=root/settings['case']
rank=node-65
source=case/('node'+str(rank))
backup=case/('node'+str(rank)+'.interrupted-iteration'+str(settings['iteration']))
active=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:procroot=os.readlink(proc/'root')
 except OSError:continue
 if procroot.startswith('/home/cyj/verified32-sentinel/.image-run.'):active.append(int(proc.name))
assert not active,'TASK_IMAGE_PROCESSES_STILL_PRESENT'
if not source.exists():
 assert backup.is_dir(),'FAILED_RESULT_NOT_FOUND'
 print(json.dumps(dict(node=node,archive='ALREADY_PRESERVED')))
else:
 assert source.is_dir() and not source.is_symlink() and source.resolve().parent==case.resolve()
 assert not backup.exists(),'INTERRUPTED_BACKUP_ALREADY_EXISTS'
 exit_code=(source/'exit').read_text().strip()
 assert exit_code in ('1','143'),'UNEXPECTED_PRIOR_EXIT'
 assert not list(source.glob('rank[0-9][0-9].json')),'PARTIAL_RANK_RESULTS_REQUIRE_REVIEW'
 source.rename(backup)
 (backup/'interruption.json').write_text(json.dumps(dict(previous_iteration=settings['iteration'],previous_exit=exit_code,
   preserved_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),reason='Test interrupted by SIGTERM; no rank measurements completed'),indent=2))
 print(json.dumps(dict(node=node,archive='PRESERVED',previous_exit=exit_code,path=str(backup))))
'''


def preserve_interrupted():
    compile(ARCHIVE, '<preserve-task-owned-results>', 'exec')
    rows = [json.loads(line) for line in (STAGE/'matrix01-relay.log').read_text(encoding='utf-8').splitlines() if line.startswith('{')]
    failures = [row for row in rows if row.get('stage') in ('CASE_FAILED','WAITING_FOR_IDLE')]
    assert len(failures)==1 and failures[0]['case']=='pr3-32p-bs256-matrix01-perf-urma', 'UNEXPECTED_INTERRUPTED_CASE'
    settings = dict(case=failures[0]['case'],iteration=21)
    remote = 'import concurrent.futures as cf,json,subprocess as sp\nopts='+repr(OPTS)+'\nprogram='+repr(ARCHIVE)+'\nsettings='+repr(settings)+'\n'
    remote += '''def one(node):
 code='node='+str(node)+'\\nsettings='+repr(settings)+'\\n'+program
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c "import sys;exec(sys.stdin.read())"'],input=code,capture_output=True,text=True,timeout=45)
 return dict(node=node,exit_code=r.returncode,result=json.loads(r.stdout) if r.returncode==0 else {'error':r.stderr[-250:]})
with cf.ThreadPoolExecutor(max_workers=4) as pool:
 for row in pool.map(one,[65,66,67,68]):print(json.dumps(row),flush=True)
'''
    compile(remote, '<bastion-preserve>', 'exec')
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    result = sp.run([ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120', *OPTS, 'root@7.221.134.132', 'python3 -c "import sys;exec(sys.stdin.read())"'], input=remote, capture_output=True, text=True, timeout=65)
    (STAGE/'interrupted21-preserve.log').write_text(result.stdout+'\n'+result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row), flush=True)
    assert result.returncode == 0 and len(rows) == 4 and all(row['exit_code'] == 0 for row in rows), 'PRESERVING_INTERRUPTED_RESULTS_FAILED'


def main():
    preserve_interrupted()
    args = STAGE/'matrix01-args.json'
    args.write_text(json.dumps(dict(phase='matrix', batch='matrix01', resume=True,
        idle_timeout_seconds=3600, idle_interval_seconds=15, idle_stable_seconds=30)), encoding='utf-8')
    sys.argv = [str(Path(suite.__file__)), '--args-file', str(args)]
    diagnostics = io.StringIO()
    with contextlib.redirect_stderr(diagnostics):
        status = suite.main()
    relay = [json.loads(line) for line in (STAGE/'matrix01-relay.log').read_text(encoding='utf-8').splitlines() if line.startswith('{')]
    completed = [row['case'] for row in relay if row.get('ranks') == 32 and row.get('phase') in ('perf', 'profile')]
    assert len(completed) == len(set(completed))
    reports = []
    for path in sorted((STAGE/'reports').glob('matrix01-export[0-9][0-9]')):
        if (path/'summary.json').is_file():
            data = json.loads((path/'summary.json').read_text(encoding='utf-8'))
            assert {row['case'] for row in data['results']} <= set(completed), 'EXPORTED_CASE_MISSING_FROM_PROGRESS'
            reports.append((len(data['results']),path,data))
    assert reports, 'PRIOR_REPORT_NOT_FOUND'
    _, old, prior = max(reports,key=lambda row:(row[0],row[1].name))
    previous_cases = {row['case'] for row in prior['results']}
    out = old
    if set(completed) != previous_cases:
        assert previous_cases <= set(completed), 'COMPLETED_RESULTS_DISAPPEARED'
        for number in range(3, 100):
            export_id = 'matrix01-export'+str(number).zfill(2)
            out = STAGE/'reports'/export_id
            if not out.exists():
                break
        else:
            raise RuntimeError('EXPORT_DIRECTORY_LIMIT')
        args = STAGE/(export_id+'-args.json')
        args.write_text(json.dumps(dict(export_id=export_id, cases=completed)), encoding='utf-8')
        sys.argv = [str(Path(collect.__file__)), '--args-file', str(args)]
        assert collect.main() == 0
    summary = json.loads((out/'summary.json').read_text(encoding='utf-8'))
    (STAGE/'resume-pending-stderr.log').write_text(diagnostics.getvalue(), encoding='utf-8')
    print(json.dumps(dict(stage='CURRENT_RESULTS', completed_runs=len(completed), performance_cases=summary['performance_cases'],
        profiling_cases=summary['profiling_cases'], comparison=summary['comparison'], root=str(out))), flush=True)
    if status == 3:
        last = relay[-1]
        assert last.get('stage') == 'WAITING_FOR_IDLE'
        states = [dict(node=row['node'], idle=list(row.get('occupancy', {}).values()).count('idle'),
            busy=list(row.get('occupancy', {}).values()).count('busy'), unknown=list(row.get('occupancy', {}).values()).count('unknown')) for row in last['nodes']]
        print(json.dumps(dict(stage='WAITING_FOR_IDLE', next_case=last['case'], nodes=states)), flush=True)
        # 本次动作是有条件续跑；此状态只证明空闲检查已完成。
        return 0
    if status:
        print(diagnostics.getvalue()[-2200:], file=sys.stderr)
        return status
    assert len(completed) == 32 and summary['performance_cases'] == 16 and summary['profiling_cases'] == 16 and len(summary['comparison']) == 8
    print('POD2_COMBINE32_MATRIX_AND_ARTIFACTS_COMPLETE', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
