"""在已准备好的 arc-vexa 环境安装共享依赖并验证 MC2 最小闭环。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


COMMIT='d33dba9f6536ad3e3fe328117e75f0dd01d67d3d'


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['commit']==COMMIT and set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    prepared=json.loads((base/'green-shared-conda-results.json').read_text())
    assert {item['host'] for item in prepared['hosts']}==set(context['hosts'])
    assert all(item.get('status')=='passed' and item.get('prefix')=='/root/miniconda3/envs/arc-vexa' for item in prepared['hosts'])
    code=Path(__file__).with_name('shared_operator_remote.py').read_bytes()
    def install_and_test(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B - --install-timeout 600']
        with (base/('green-shared-mc2-'+host+'.log')).open('wb') as log:
            p=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=5000)
        assert p.stdout,'remote_result_missing'
        return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(install_and_test,context['hosts']))
    report=dict(commit=COMMIT,hosts=results)
    (base/'green-shared-mc2-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if not all(item.get('status')=='passed' and item['ssh_exit_code']==0 for item in results):
        print(json.dumps(report),file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='shared_mc2_driver',error_type=type(exc).__name__,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
