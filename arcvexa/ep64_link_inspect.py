"""只读核对 180 的编译 sysroot、链接日志和 URMA 动态符号，不执行产物或测试。"""
import argparse
import json
import os
from pathlib import Path
import subprocess


REMOTE = r'''
import hashlib,json,re,signal,subprocess
from pathlib import Path
signal.alarm(100)
root=Path('/home/c00996840/ai/ArcVexa')
tool=root/'.arcvexa/toolchains/gcc13'
def command(argv):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
    assert p.returncode==0, 'static_inspection_command_failed'
    return p.stdout.decode(errors='replace')
compiler=str(tool/'bin/aarch64-conda-linux-gnu-c++')
sysroot=command([compiler,'-print-sysroot']).strip()
logs=[]
for name in ('original_headers','vendor_signature'):
    path=root/'.arcvexa/probes/cann-20261015'/(name+'.log')
    lines=path.read_text(errors='replace').splitlines()
    compile_errors=[line[:350] for line in lines if 'error:' in line and 'ld returned' not in line]
    undefined=sorted(set(re.findall(r'undefined reference to [`\x27]([^\x27]+)\x27','\n'.join(lines))))
    warnings=[line[:300] for line in lines if 'needed by' in line or 'not found' in line]
    logs.append(dict(name=name,compile_errors=compile_errors[:4],undefined_symbols=undefined[:24],link_warnings=warnings[:8]))
hal=Path('/usr/local/Ascend/driver/lib64/driver/libascend_hal.so')
dynamic=command(['readelf','-d',str(hal)])
needed=re.findall(r'\(NEEDED\).*\[([^]]+)\]',dynamic)
search_paths=re.findall(r'\((?:RUNPATH|RPATH)\).*\[([^]]+)\]',dynamic)
required={'urma_delete_jfr','urma_get_jfc_opt','urma_active_jfs'}
folders=[Path(p) for p in ('/lib64','/usr/lib64','/usr/local/lib64','/usr/local/Ascend/driver/lib64/common',
    '/usr/local/Ascend/driver/lib64/driver','/home/Ascend/cann-9.2.0/lib64','/usr/local/Ascend/cann-9.2.0/lib64',
    '/home/anaconda3/envs/arc-vexa/lib')]+[tool/'lib']
candidates=[]
seen=set()
for folder in folders:
    for path in folder.glob('liburma.so*'):
        if not path.is_file(): continue
        real=path.resolve()
        if str(real) in seen: continue
        seen.add(str(real))
        output=command(['nm','-D','--defined-only',str(real)])
        names={line.rsplit(None,1)[-1].split('@')[0] for line in output.splitlines() if line.strip()}
        with real.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
        candidates.append(dict(path=str(real),sha256=digest,required_symbols_present=sorted(required&names),
            required_symbols_missing=sorted(required-names)))
receipt=json.loads((root/'run/scripts/ep64-deepep-build-result.json').read_text())
files=['/usr/include/stdlib.h','/usr/lib64/crt1.o','/usr/lib64/crti.o','/usr/lib64/libc.so','/lib64/libc.so.6']
result=dict(inspection_complete=True,read_only=True,host='141.61.54.180',compiler_sysroot=sysroot,
    host_link_files={p:dict(exists=Path(p).is_file(),realpath=str(Path(p).resolve())) for p in files},
    saved_link_logs=logs,driver_hal_needed=needed,driver_hal_search_paths=search_paths,urma_libraries=candidates,
    prior_backend_build={k:receipt[k] for k in ('status','failed_stage','log','python_build_backend_import_passed') if k in receipt},
    wheels=[p.name for p in (root/'.arcvexa/packages/ep64-deepep').glob('*.whl')],
    build_products_executed=False,tests_run=False,npu_tests_run=False)
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    with (base/'ep64-link-inspect.log').open('wb') as log:
        p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
            '-o','ConnectTimeout=15','root@141.61.54.180','python3 -B -'],env=env,input=REMOTE.encode(),
            stdout=subprocess.PIPE,stderr=log,timeout=125)
        log.write(p.stdout)
    assert p.returncode==0 and p.stdout, 'read_only_link_inspection_failed_read_saved_log'
    result=json.loads(p.stdout)
    (base/'ep64-link-inspection.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':
    main()
