"""部署安装参数支持，并发准备两台服务器的 MC2 环境与最小闭环。"""
import concurrent.futures
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from deploy_green import main as deploy_platform


def main():
    base=Path.cwd()
    scripts=Path(__file__).resolve().parent
    output=io.StringIO()
    with contextlib.redirect_stdout(output):
        deploy_platform()
    deployment=json.loads(output.getvalue())
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['commit']=='6bec352eff3fe66a07612e59d50113eab31c6f2a'
    code=(scripts/'bootstrap_mc2_remote.py').read_text(encoding='utf-8')
    def bootstrap(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','root@'+host,'python3 -']
        with (base/('arcvexa-mc2-bootstrap-'+host+'.log')).open('wb') as log:
            p=subprocess.run(command,input=code.encode(),stdout=subprocess.PIPE,stderr=log,timeout=1740)
        if p.stdout:
            result=json.loads(p.stdout)
        else:
            result=dict(status='failed',error='remote_result_missing',exit_code=p.returncode)
        result['ssh_exit_code']=p.returncode
        return dict(host=host,**result)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(bootstrap,context['hosts']))
    report=dict(commit=context['commit'],platform_deployment=deployment,hosts=results)
    (base/'arcvexa-mc2-bootstrap-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if all(item.get('status')=='passed' and item['ssh_exit_code']==0 for item in results):
        print(json.dumps(report))
        return 0
    print(json.dumps(dict(commit=context['commit'],hosts=results)),file=sys.stderr)
    return 1


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='mc2_bootstrap_driver',error_type=type(exc).__name__,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
