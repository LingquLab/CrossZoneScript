"""内网分发已校验依赖，两台离线补装通过后复用 MC2 构建与双卡验证入口。"""
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from shared_mc2 import COMMIT, main as run_mc2


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['commit']==COMMIT and set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    assert Path(context['source'])==Path('D:/cross_zone/ArcVexa')
    prepared=json.loads((base/'green-windows-wheel-results.json').read_text())
    assert prepared['status']=='passed'
    wheelhouse=Path(context['source'])/'.arcvexa/wheelhouse/py312-aarch64'
    manifest=json.loads((wheelhouse/'manifest.json').read_text())
    assert manifest['wheels']==prepared['wheels'],'prepared_wheel_manifest_changed'
    files=[]
    for item in manifest['wheels']:
        assert item['filename']==Path(item['filename']).name
        path=wheelhouse/item['filename']
        assert not path.is_symlink() and path.stat().st_size==item['size']
        assert hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256']
        files.append(path)
    files.append(wheelhouse/'manifest.json')
    target='/home/c00996840/ai/ArcVexa/.arcvexa/wheelhouse/py312-aarch64'
    prepare="from pathlib import Path; root=Path('/home/c00996840/ai/ArcVexa'); assert (root/'REVISION').read_text().strip()=="+repr(COMMIT)+"; destination=root/'.arcvexa/wheelhouse/py312-aarch64'; assert destination.resolve().is_relative_to(root.resolve()); destination.mkdir(parents=True,exist_ok=True)\n"
    code=Path(__file__).with_name('install_shared_wheels_remote.py').read_bytes()
    def install(host):
        with (base/('green-offline-dependencies-'+host+'.log')).open('wb') as log:
            ssh=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host]
            subprocess.run(ssh+['/usr/bin/python3.11 -B -'],input=prepare.encode('utf-8'),stdout=log,stderr=log,check=True,timeout=45)
            scp=str(Path(context['ssh']).with_name('scp.exe' if os.name=='nt' else 'scp'))
            command=[scp,'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                     '-o','ConnectTimeout=15',*map(str,files),'root@'+host+':'+target+'/']
            subprocess.run(command,stdout=log,stderr=log,check=True,timeout=300,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            checked=subprocess.run(ssh+['/usr/bin/python3.11 -B -'],input=code,stdout=subprocess.PIPE,stderr=log,timeout=480)
        assert checked.stdout,'offline_install_result_missing'
        return dict(host=host,ssh_exit_code=checked.returncode,**json.loads(checked.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(install,context['hosts']))
    report=dict(commit=COMMIT,offline_dependencies=results)
    passed=all(item['ssh_exit_code']==0 and item.get('status')=='passed' for item in results)
    (base/'green-offline-dependencies-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if passed:
        captured=io.StringIO()
        with contextlib.redirect_stdout(captured),contextlib.redirect_stderr(captured):
            code=run_mc2()
        report['mc2']=json.loads(captured.getvalue())
        passed=code==0
    report['status']='passed' if passed else 'failed'
    (base/'green-offline-mc2-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if passed:
        print(json.dumps(report))
    else:
        fields=('host','status','installation_passed','api_import_passed','npu_smoke_passed','cleanup',
                'failed_stage','error_type','reason','diagnostics','devices')
        failure=dict(status='failed',commit=COMMIT,
                     offline_dependencies=[{key:item[key] for key in fields if key in item} for item in results],
                     mc2=[{key:item[key] for key in fields if key in item} for item in report.get('mc2',{}).get('hosts',[])],
                     logs_saved_locally=True)
        print(json.dumps(failure),file=sys.stderr)
    return 0 if passed else 1


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='offline_mc2_driver',error_type=type(exc).__name__,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
