#!/usr/bin/env python3
# 功能：将蓝区一键脚本包安装到用户工作区，填入已授权环境配置，只运行只读环境核对。
# 资源：不覆盖用户已有文件，不编译、不启动NPU；库存和认证记录复制到本地site目录。
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    archive=Path(__file__).with_name('megamoe-oneclick.zip').read_bytes()
    if hashlib.sha256(archive).hexdigest()!='2dd3642043e1fd01e75a5ee4b99491389adc3f6983446b26b235103fab558a10':
        raise RuntimeError('脚本包哈希不一致')
    workspace=Path(args['workspace']);target=workspace/'megamoe-oneclick'
    state=Path.cwd()/'pod64-preflight'
    if target.exists():
        raise RuntimeError('安装目录已存在；先检查之前的安装，不覆盖')
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        manifest=json.loads(bundle.read('PACKAGE.json'))
        for info in bundle.infolist():
            path=Path(info.filename)
            if path.is_absolute() or '..' in path.parts or info.is_dir():
                raise RuntimeError('不合法的包路径')
            content=bundle.read(info)
            if info.filename!='PACKAGE.json' and hashlib.sha256(content).hexdigest()!=manifest['files'][info.filename]:
                raise RuntimeError('包文件哈希不一致')
        target.mkdir()
        for info in bundle.infolist():
            path=target/info.filename;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(bundle.read(info))
    site=target/'site';site.mkdir()
    for name in ('clusters.json','builder-cluster.json','env_list.json','hccl-qualification-result.json'):
        shutil.copyfile(state/name,site/name)
    config=dict(workspace=str(workspace),tssh=str(workspace/'TileXR-pr-268/tools/tssh/tssh.cmd'),
        clusters=str(site/'clusters.json'),builder_clusters=str(site/'builder-cluster.json'),
        env_list=str(site/'env_list.json'),qualification=str(site/'hccl-qualification-result.json'),
        image=args['image'],seed_root=args['remote_root'],seed_container='megamoe-full64-979aa1f-a2',
        remote_runs='/tmp/megamoe-oneclick',session_id=args['session_id'])
    (target/'site.json').write_text(json.dumps(config,indent=2),encoding='utf-8')
    env=os.environ.copy();env['PYTHONUTF8']='1'
    result=subprocess.run([sys.executable,str(target/'run.py'),'--check','--run-id','installation-check'],
        capture_output=True,text=True,encoding='utf-8',env=env,timeout=130)
    (state/'oneclick-install-check.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    check=target/'checks/installation-check/result.json'
    saved=json.loads(check.read_text()) if check.exists() else {}
    report=dict(status='PASS' if result.returncode==0 and saved.get('status')=='PASS' else 'FAIL',
        installation_directory=str(target),entry=str(target/'run.cmd'),check_exit=result.returncode,
        environment_checked_hosts=saved.get('hosts',0),qualification_reused=saved.get('qualification_reused'),
        npu_workload_started=False,package_sha256=hashlib.sha256(archive).hexdigest())
    (state/'oneclick-install-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
    if report['status']!='PASS':raise SystemExit(1)


if __name__=='__main__':main()
