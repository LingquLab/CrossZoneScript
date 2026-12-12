"""在54构建并另存自包含32p代码和wheel的镜像。"""
import argparse
import json
from pathlib import Path

from direct_ssh import DirectSSH
from session_ssh import HELPER
from deploy_four_direct import remote_script


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    previous=Path.cwd()/'runs/pr3-green32-power2-rebuild-test-20261212/1/execution/ep32-result.json'
    evidence=json.loads(previous.read_text(encoding='utf-8'))
    assert evidence['status']=='PASS' and evidence['world_size']==32
    code=Path(__file__).with_name('backup32_image_host.py').read_text(encoding='utf-8')
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        report=ssh.run('7.248.102.54',remote_script(code,'EVIDENCE='+repr(evidence)+'\n'),
                       'backup32',timeout=3000)
    (args.args_file.parent/'backup32.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)
    assert report.get('standalone_code_and_wheel') and report.get('archive_sha256'),report


if __name__=='__main__':
    main()
