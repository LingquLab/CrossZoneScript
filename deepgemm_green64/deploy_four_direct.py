"""使用此前凭据直连，在57打包并优先部署65至68。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from direct_ssh import DirectSSH
from session_ssh import HELPER


INVENTORY = r'''
import json,os,pathlib,platform,shutil,subprocess
def disk(p):
    stat=os.statvfs(p)
    return dict(free=stat.f_bavail*stat.f_frsize,free_inodes=stat.f_favail,
                readonly=bool(stat.f_flag & os.ST_RDONLY))
result=dict(arch=platform.machine(),local=disk('/'),ram=disk('/dev/shm'),
            share=disk('/share/c00996840/ai'),docker=shutil.which('docker'),
            dockerd=shutil.which('dockerd'),runc=shutil.which('runc'),
            uburma=sum(p.is_char_device() for p in pathlib.Path('/dev/uburma').glob('*')),
            ummu=pathlib.Path('/dev/ummu/tid').is_char_device())
if result['docker']:
    proc=subprocess.run(['docker','info','--format','{{.DockerRootDir}}'],capture_output=True,
                        text=True,timeout=15)
    if proc.returncode==0:
        result['docker_root']=proc.stdout.strip()
        result['docker_storage']=disk(result['docker_root'])
print(json.dumps(result))
'''


def remote_script(code, prelude=''):
    return prelude+"""
try:
    exec(compile("""+repr(code)+""",'pr3-remote-operation','exec'))
except Exception as error:
    import json
    print(json.dumps(dict(error=type(error).__name__+' '+str(error)[-1800:])),flush=True)
    raise
"""


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    folder=Path(__file__).parent
    output=args.args_file.parent
    hosts=['7.248.102.'+str(i) for i in (65,66,67,68)]
    with DirectSSH(output/'direct-logs',HELPER) as ssh:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            inventory=list(pool.map(lambda h:ssh.run(h,INVENTORY,'inventory-'+h.rsplit('.',1)[1],timeout=40),
                                    [*hosts,'7.248.102.57']))
        (output/'inventory.json').write_text(json.dumps(inventory,indent=2))
        invalid=[r for r in inventory if r['status']!='queried' or r.get('arch')!='aarch64']
        if invalid:
            print(json.dumps(dict(error='inventory prerequisite failed',nodes=invalid)),flush=True)
            raise RuntimeError('direct inventory failed')
        report=ssh.run('7.248.102.57',remote_script((folder/'build_portable_image.py').read_text(encoding='utf-8')),
                       'build-image',timeout=7800)
        (output/'portable-image.json').write_text(json.dumps(report,indent=2))
        if report['status']!='queried' or not report.get('image_id'):
            print(json.dumps(dict(error='image build failed',result=report)),flush=True)
            raise RuntimeError('image build failed')
        code=(folder/'start_priority_container.py').read_text(encoding='utf-8')
        shared_runtime=(folder/'shared_image_container.py').read_text(encoding='utf-8')
        def deploy(host):
            prelude='REPORT='+repr(report)+'\nHOST='+repr(host)+'\nSHARED_RUNC='+repr(shared_runtime)+'\n'
            return ssh.run(host,remote_script(code,prelude),'deploy-'+host.rsplit('.',1)[1],timeout=2150)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            deployed=list(pool.map(deploy,hosts))
        result=dict(image=report,inventory=inventory,deployments=deployed,npu_workloads_started=False)
        (output/'deployments.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(result),flush=True)
        if any(row['status']=='unverified' for row in deployed):
            raise RuntimeError('target deployment requires recovery; inspect saved per-host result')


if __name__=='__main__':
    main()
