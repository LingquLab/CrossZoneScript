"""只读本地检查点查询320项进度；不连接POD，不启动容器或NPU。"""
import argparse
import json
from pathlib import Path
import re


def read_status(ready):
    ready=Path(ready)
    path=ready/'summary.json'
    prepared=json.loads(path.read_text()) if path.is_file() else {}
    result=dict(status=prepared.get('status','NOT_PREPARED'),expected_cases=320,cases_passed=0,
                cases_failed=0,cases_pending=320,active_suite=None,active_case=None,npu_test_run=False)
    current=ready/'current-run.json'
    if not current.is_file():
        result['preparation_stage']=prepared.get('active_stage');result['reason']=prepared.get('reason')
        return result
    run_id=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
    work=ready.parent/('all-nightly-'+run_id);path=work/'summary.json'
    result.update(run_id=run_id,results_directory=str(work))
    if not path.is_file():result['status']='STARTING';return result
    summary=json.loads(path.read_text());suites=list(summary.get('suites',[]))
    active=summary.get('active_run_id')
    if active and not any(row['run_id']==active for row in suites):
        assert re.fullmatch('[A-Za-z0-9_.-]{1,64}',active)
        child=ready.parent/('dispatch-nightly-'+active)/'summary.json'
        if child.is_file():
            live=json.loads(child.read_text());suites.append(live)
            result.update(active_suite=summary.get('active_suite'),active_case=live.get('active_case'),
                          active_status=live.get('status'),active_cases=live.get('active_cases'),
                          npu_may_be_active=live.get('npu_may_be_active'))
    passed=sum(row.get('cases_passed',0) for row in suites);failed=sum(row.get('cases_failed',0) for row in suites)
    result.update(status=summary['status'],cases_passed=passed,cases_failed=failed,cases_pending=320-passed-failed,
                  npu_test_run=summary.get('npu_test_run',False) or any(row.get('npu_test_run',False) for row in suites),
                  updated_at=summary.get('updated_at'),reason=summary.get('reason'))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
    print(json.dumps(read_status(Path.cwd()/('dispatch-nightly-ready-'+revision[:12]))))
