"""使用已封装的共享镜像部署53至56，无需重新打包。"""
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
    source="""import json,pathlib
p=pathlib.Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/deepep-pr3-green64-2ff3f36-cann921-20261212.json')
report=json.loads(p.read_text())
assert report['image_id']=='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
print(json.dumps(report))
"""
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        report=ssh.run('7.248.102.65',source,'image-manifest',timeout=35)
        assert report['status']=='queried',report
        code=(folder/'start_priority_container.py').read_text(encoding='utf-8')
        shared=(folder/'shared_image_container.py').read_text(encoding='utf-8')
        def deploy(suffix):
            host='7.248.102.'+str(suffix)
            prelude='REPORT='+repr(report)+'\nHOST='+repr(host)+'\nSHARED_RUNC='+repr(shared)+'\n'
            return ssh.run(host,remote_script(code,prelude),'deploy-'+str(suffix),timeout=2150)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            nodes=list(pool.map(deploy,(53,54,55,56)))
    result=dict(image_id=report['image_id'],deployments=nodes,npu_workloads_started=False)
    (args.args_file.parent/'deployments.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    assert all(node['status']=='running' for node in nodes),'remaining deployment incomplete'


if __name__=='__main__':
    main()
