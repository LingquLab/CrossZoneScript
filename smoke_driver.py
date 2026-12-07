"""下发固定平台smoke脚本，使用已配置专用SSH通道启动首台controller。"""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={}
    base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    preflight=json.loads((base/'a5-smoke-preflight.json').read_text())
    assert len(preflight['hosts'])==2 and all(all(h['sdk']['mc2_apis'].values()) for h in preflight['hosts'])
    root='/home/c00996840/ai/ArcVexa';target=root+'/run/scripts/a5-ep16-clos-20261207/smoke_remote.py'
    local=Path(__file__).with_name('smoke_remote.py')
    options=['-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new']
    scp=str(Path(context['ssh']).with_name('scp.exe')) if os.name=='nt' else shutil.which('scp')
    with (base/'a5-platform-smoke-driver.log').open('ab') as log:
        for host in context['hosts']:
            p=subprocess.run([scp,*options,str(local),'root@'+host+':'+target],stdout=log,stderr=log,timeout=35)
            assert p.returncode==0,'smoke_script_copy_failed'
        p=subprocess.run([context['ssh'],*options,'root@141.62.19.18',shlex.join(['python3','-u',target,'--run'])],stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=log,timeout=1400)
        (base/'a5-platform-smoke-stdout.log').write_bytes(p.stdout)
        result=json.loads(p.stdout);result['ssh_exit_code']=p.returncode
        result['not_tested']={'tilexr':'native_libraries_not_installed','deepep-lueelu':'sdk_not_installed; no adaptation authorized','deepep-ascend':'sdk_not_installed; no adaptation authorized'}
        (base/'a5-platform-smoke-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,ensure_ascii=True))
    return 0 if p.returncode==0 and result['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
