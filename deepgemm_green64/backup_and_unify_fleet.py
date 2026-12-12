"""先保存已验证镜像，再将八台主机的任务容器统一为deepep-tilexr-pr3。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from direct_ssh import DirectSSH
from session_ssh import HELPER
from deploy_four_direct import remote_script


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    folder=Path(__file__).parent
    runs=Path.cwd()/'runs'
    ep8=json.loads((runs/'pr3-green65-ep8-mte-smoke-20261212/2/execution/ep8-result.json').read_text(encoding='utf-8'))
    ep16=json.loads((runs/'pr3-green65-66-ep16-mte-urma-20261212/3/execution/ep16-result.json').read_text(encoding='utf-8'))
    evidence=dict(ep8=ep8,ep16=ep16)
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        code=(folder/'backup_verified_image_host.py').read_text(encoding='utf-8')
        backup=ssh.run('7.248.102.54',remote_script(code,'EVIDENCE='+repr(evidence)+'\n'),
                       'verified-image-backup',timeout=2700)
        (args.args_file.parent/'backup.json').write_text(json.dumps(backup,indent=2))
        assert backup.get('archive_sha256') and backup['status']=='queried',backup
        code=(folder/'rename_container_host.py').read_text(encoding='utf-8')
        def rename(suffix):
            host='7.248.102.'+str(suffix)
            result=ssh.run(host,remote_script(code,'HOST='+repr(host)+'\n'),'rename-'+str(suffix),timeout=240)
            (args.args_file.parent/('rename-'+str(suffix)+'.json')).write_text(json.dumps(result,indent=2))
            return result
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            nodes=list(pool.map(rename,(65,66,67,68,53,54,55,56)))
    result=dict(backup=backup,containers=nodes,npu_workloads_started=False)
    (args.args_file.parent/'fleet-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    assert all(row.get('container')=='deepep-tilexr-pr3' and row.get('status')=='running' and
               row.get('artifacts_verified') for row in nodes),'container rename incomplete; inspect per-host records'


if __name__=='__main__':
    main()
