"""按既有诊断中的 PID 停止废弃的两次旧环境安装，保留缓存。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    pids={'141.62.19.18':3729481,'141.62.19.63':1439981}
    assert set(context['hosts'])==set(pids)
    prior=json.loads((base/'arcvexa-mc2-bootstrap-results.json').read_text())
    assert prior['commit']=='fb81ed926c929cc4ab269bee4c4e3692adc800fc'
    assert all(item.get('installation_resumed') and item.get('failed_stage')=='wait_existing_install' for item in prior['hosts'])
    code=Path(__file__).with_name('stop_legacy_pip_remote.py').read_bytes()
    def stop(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B - '+str(pids[host])]
        with (base/('green-legacy-pip-stop-'+host+'.log')).open('wb') as log:
            p=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=90)
        assert p.stdout,'remote_result_missing'
        return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(stop,context['hosts']))
    (base/'green-legacy-pip-stop-results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
    report=dict(hosts=results)
    if not all(item['status']=='passed' and item['ssh_exit_code']==0 for item in results):
        print(json.dumps(report),file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='stop_owned_legacy_pip',error_type=type(exc).__name__,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
