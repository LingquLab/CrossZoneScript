"""只读提取 180 的后端构建错误，并比较隔离/CANN 激活后的构建后端导入。"""
import argparse
import json
import os
from pathlib import Path
import subprocess


REMOTE=r'''
import json,os,re,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
receipt=json.loads((root/'run/scripts/ep64-deepep-build-result.json').read_text())
text=Path(receipt['log']).read_text(errors='replace')
lines=text.splitlines()
selected=[line[:350] for line in lines if re.search(r'backend|build_meta|Cannot import|ModuleNotFoundError|ImportError',line,re.I)
          and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
python='/home/anaconda3/envs/arc-vexa/bin/python'
probe='import json,setuptools,setuptools.build_meta,wheel; print(json.dumps(dict(setuptools=setuptools.__version__,setuptools_file=setuptools.__file__,wheel=wheel.__file__)))'
env=dict(os.environ)
env['LD_LIBRARY_PATH']=str(root/'.arcvexa/toolchains/gcc13/lib')+':/home/anaconda3/envs/arc-vexa/lib:'+env.get('LD_LIBRARY_PATH','')
checks=[]
for name,argv in [('isolated',[python,'-I','-B','-c',probe]),('cann_activated',['bash','-c','source "$1" >/dev/null || exit $?; exec "$2" -B -c "$3"',
    'arcvexa-inspect','/usr/local/Ascend/cann-9.2.0/set_env.sh',python,probe])]:
    p=subprocess.run(argv,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    checks.append(dict(name=name,exit_code=p.returncode,stdout=p.stdout.decode(errors='replace')[:1200],stderr=p.stderr.decode(errors='replace')[-5000:]))
print(json.dumps(dict(inspection_complete=True,read_only=True,saved_result=receipt,backend_excerpt=selected[-18:],import_checks=checks,
                     wheel_files=[p.name for p in (root/'.arcvexa/packages/ep64-deepep').glob('*.whl')],npu_tests_run=False)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    with (base/'ep64-build-inspect.log').open('wb') as log:
        p=subprocess.run([context['ssh'],'-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
            '-o','ConnectTimeout=15','root@141.61.54.180','python3 -B -'],input=REMOTE.encode(),env=env,
            stdout=subprocess.PIPE,stderr=log,timeout=120)
        log.write(p.stdout)
    assert p.returncode==0 and p.stdout, 'read_only_build_inspection_failed'
    result=json.loads(p.stdout)
    (base/'ep64-build-inspection.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__': main()
