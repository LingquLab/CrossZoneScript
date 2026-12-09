"""把独立运行需要的脚本和说明打成ZIP；只读取明确列出的代码文件。"""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from nightly import HERE, controller_revision

FILES=(
    'nightly.py','nightly.cmd','RUN_NIGHTLY.md','nightly_cases.json',
    'pod_prepare_dispatch_nightly.py','pod_prepare_dispatch.py','pod_prepare_burst_nightly.py','pod_stage_basic.py',
    'remote_prepare_dispatch.py','remote_stage_basic.py','remote_dispatch_control.py',
    'pod_run_dispatch_nightly.py','pod_run_grouped_nightly.py','nightly_records.py','pod_run_all_nightly.py','nightly_launch_files.py','nightly_status.py',
    'burst_matrix.py','pod_transport.py','pod_ssh_auth.py','native_ssh_probe.py',
    'pod_host_readiness.py','pod_read_nightly_preparation.py',
)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    revision=controller_revision();content={name:(HERE/name).read_bytes() for name in FILES}
    manifest=json.loads(content['nightly_cases.json'])
    release=dict(controller_revision=revision,expected_cases=320,sources=manifest['sources'],
                 files_sha256={name:hashlib.sha256(data).hexdigest() for name,data in content.items()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(args.output,'w',zipfile.ZIP_DEFLATED) as bundle:
        for name,data in content.items():bundle.writestr(name,data)
        bundle.writestr('RELEASE.json',json.dumps(release,indent=2)+'\n')
    print(json.dumps(dict(archive=str(args.output.resolve()),sha256=hashlib.sha256(args.output.read_bytes()).hexdigest(),
                         controller_revision=revision,files=len(content)+1,expected_cases=320)))


if __name__=='__main__':main()
