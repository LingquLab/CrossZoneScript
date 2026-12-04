#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""只读查看本会话 MTE 测试进度及 Pod 0 的本任务进程，不重启或停止任务。"""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys
from deploy_run import connect_recovery, remote
from prepare import ROOT, REMOTE

logging.disable(logging.CRITICAL)
prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
report={'checked_at_utc':datetime.now(timezone.utc).isoformat(),'completed_cases':[],
        'attempt_recorded':(ROOT/'mte-first16-attempt.json').is_file()}
for name,path in [('progress',ROOT/'mte-first16-progress.json'),
                  ('terminal',ROOT.parent/'first48-mte-first16.json')]:
    if path.is_file():
        try:
            data=json.loads(path.read_text(encoding='utf-8'))
            report[name]={'updated_utc':datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat(),
                          'stage':data.get('stage'),'error_type':data.get('error_type'),
                          'completed_cases':[r['index'] for r in data.get('completed_cases',[])]}
            if name=='terminal':
                report[name]['status']=data.get('status')
            report['completed_cases']=report[name]['completed_cases']
        except ValueError:
            report[name]={'write_in_progress':True}
try:
    with connect_recovery(0,[]) as client:
        code='''import json
from pathlib import Path
root=Path(REMOTE)
binary=str(root/'bench-build/urma_bench').encode()
ranks=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        args=p.read_bytes().split(b'\\0')
        if args and args[0]==binary:
            ranks.append(int(args[1]))
    except (FileNotFoundError,PermissionError,ProcessLookupError,ValueError,IndexError):
        continue
attempts=sorted((root/'results-mte').glob('case*-node0-attempt.json'))
last=attempts[-1] if attempts else None
print(json.dumps({'node':0,'present_test_ranks':sorted(ranks),
    'last_case_attempt':last.name if last else None,
    'node0_completed_results':len(list((root/'results-mte').glob('*/result.json')))}))
'''.replace('REMOTE',repr(REMOTE))
        report['remote']=remote(client,code,20)
except Exception as exc:
    report['remote_status_error']=type(exc).__name__
print(json.dumps(report),flush=True)
