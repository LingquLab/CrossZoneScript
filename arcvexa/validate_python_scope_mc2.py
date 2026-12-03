"""验证包检查范围，部署固定修正版，再复用 MC2 安装、API 与双卡验证入口。"""
import concurrent.futures
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys

from deploy_green import main as deploy_platform
from shared_mc2 import COMMIT, main as run_mc2


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    code=Path(__file__).with_name('python_scope_remote.py').read_bytes()
    def inspect(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B -']
        with (base/('green-python-scope-'+host+'.log')).open('wb') as log:
            checked=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=210)
        assert checked.returncode==0 and checked.stdout,'python_scope_preflight_failed'
        return dict(host=host,**json.loads(checked.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        preflight=list(pool.map(inspect,context['hosts']))
    report=dict(commit=COMMIT,python_scope=preflight)
    (base/'green-python-scope-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    captured=io.StringIO()
    with contextlib.redirect_stdout(captured):
        deploy_platform()
    report['platform_deployment']=json.loads(captured.getvalue())
    captured=io.StringIO()
    with contextlib.redirect_stdout(captured),contextlib.redirect_stderr(captured):
        code=run_mc2()
    report['mc2']=json.loads(captured.getvalue())
    report['status']='passed' if code==0 else 'failed'
    (base/'green-isolated-mc2-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if code:
        fields=('host','status','installation_passed','api_import_passed','npu_smoke_passed','cleanup',
                'failed_stage','error_type','reason','diagnostics','devices','summary','rank_statuses')
        print(json.dumps(dict(status='failed',commit=COMMIT,deployment_passed=True,
                              python_scope=[{key:item[key] for key in ('host','inherited_check_exit','isolated_check_exit')} for item in preflight],
                              mc2=[{key:item[key] for key in fields if key in item} for item in report['mc2']['hosts']],
                              logs_saved_locally=True)),file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='python_scope_mc2_driver',error_type=type(exc).__name__,
                              reason=str(exc) if isinstance(exc,AssertionError) else None,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
