"""共享基础验证通过后，依次构建并验证 TileXR 和两个 DeepEP。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


COMMIT='d33dba9f6536ad3e3fe328117e75f0dd01d67d3d'
BACKENDS=('tilexr','deepep-lueelu','deepep-ascend','support-tools')


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['commit']==COMMIT and set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    prerequisite=json.loads((base/'green-shared-mc2-results.json').read_text())
    assert prerequisite['commit']==COMMIT,'prerequisite_revision_changed'
    assert {item['host'] for item in prerequisite['hosts']}==set(context['hosts'])
    if not all(item.get('status')=='passed' and item.get('cleanup')=='completed' for item in prerequisite['hosts']):
        raise RuntimeError('shared_mc2_prerequisite_failed_no_backend_install_or_test_started')
    report=dict(commit=COMMIT,backends=[])
    for backend in BACKENDS:
        code=Path(__file__).with_name('shared_tools_remote.py' if backend=='support-tools' else 'shared_operator_remote.py').read_bytes()
        def run(host):
            remote_command='/usr/bin/python3.11 -B -'
            if backend!='support-tools':
                remote_command+=' --backend '+backend
            command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                     '-o','ConnectTimeout=15','root@'+host,remote_command]
            with (base/('green-shared-'+backend+'-'+host+'.log')).open('wb') as log:
                p=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=5400)
            assert p.stdout,'remote_result_missing'
            return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(run,context['hosts']))
        report['backends'].append(dict(backend=backend,hosts=results))
        (base/'green-shared-backends-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        if not all(item.get('status')=='passed' and item['ssh_exit_code']==0 for item in results):
            print(json.dumps(report),file=sys.stderr)
            return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='shared_backends_driver',error_type=type(exc).__name__,
                              reason=str(exc) if isinstance(exc,RuntimeError) else None,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
