#!/usr/bin/env python3
# 功能：更新已安装的一键包，保留站点配置和失败检查，再执行只读检查。
# 资源：更新前核对旧包全部文件，用户改过的文件不覆盖；不编译或启动NPU。
import argparse,hashlib,io,json,os
from pathlib import Path
import subprocess,sys,zipfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    target=Path(args['workspace'])/'megamoe-oneclick';state=Path.cwd()/'pod64-preflight'
    body=Path(__file__).with_name('megamoe-oneclick.zip').read_bytes()
    if hashlib.sha256(body).hexdigest()!='2dd3642043e1fd01e75a5ee4b99491389adc3f6983446b26b235103fab558a10':raise RuntimeError('包校验失败')
    old=json.loads((target/'PACKAGE.json').read_text())
    for name,expected in old['files'].items():
        if hashlib.sha256((target/name).read_bytes()).hexdigest()!=expected:raise RuntimeError('已安装文件被修改：'+name)
    with zipfile.ZipFile(io.BytesIO(body)) as bundle:
        new=json.loads(bundle.read('PACKAGE.json'))
        for name,expected in new['files'].items():
            path=Path(name)
            if path.is_absolute() or '..' in path.parts:raise RuntimeError('不合法路径')
            if hashlib.sha256(bundle.read(name)).hexdigest()!=expected:raise RuntimeError('包文件校验失败')
        backup=state/'oneclick-package-before-v2.json';backup.write_text(json.dumps(old,indent=2))
        for name in [*new['files'],'PACKAGE.json']:
            path=target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(bundle.read(name))
    env=os.environ.copy();env['PYTHONUTF8']='1'
    r=subprocess.run([sys.executable,str(target/'run.py'),'--check','--run-id','installation-check-v2'],capture_output=True,text=True,encoding='utf-8',env=env,timeout=130)
    (state/'oneclick-install-check-v2.log').write_text(r.stdout+'\n'+r.stderr,encoding='utf-8')
    p=target/'checks/installation-check-v2/result.json';saved=json.loads(p.read_text()) if p.exists() else {}
    report=dict(status='PASS' if r.returncode==0 and saved.get('status')=='PASS' else 'FAIL',installation_directory=str(target),entry=str(target/'run.cmd'),check_exit=r.returncode,environment_checked_hosts=saved.get('hosts',0),qualification_reused=saved.get('qualification_reused'),npu_workload_started=False,package_sha256=hashlib.sha256(body).hexdigest())
    (state/'oneclick-install-result-v2.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    if report['status']!='PASS':raise SystemExit(1)


if __name__=='__main__':main()
