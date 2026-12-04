"""只读检查上次部署失败的代理证据、Conda 日志和残留；默认不重试任何安装。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from ep64_preflight import HOSTS


REMOTE = r'''
import json,os,re,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
receipt=json.loads((root/'run/scripts/ep64-deploy-result.json').read_text())
log=Path(receipt['log']).read_text(errors='replace')
errors=[line.strip()[:240] for line in log.splitlines()
        if re.search(r'Error|Exception|failed|HTTP|Conda|Unable|not found|permission|Cannot',line,re.I)
        and not re.search(r'password|secret|authorization|PRIVATE KEY|access[_-]?token',line,re.I)]
active=[]
for process in Path('/proc').iterdir():
    if not process.name.isdigit(): continue
    try: argv=process.joinpath('cmdline').read_bytes().split(b'\0')
    except OSError: continue
    if any(b'install_miniconda.sh' in a for a in argv) or (any(b'/home/anaconda3/bin/conda' in a for a in argv) and b'arc-vexa' in b' '.join(argv)):
        active.append(int(process.name))
prefix=Path('/home/anaconda3/envs/arc-vexa')
cache=Path('/home/anaconda3/pkgs')
cached=sorted(p.name for p in cache.iterdir() if p.name.startswith(('python-3.12.','gxx_linux-aarch64-','gcc_impl_linux-aarch64-'))) if cache.is_dir() else []
report={k:receipt[k] for k in ('candidate','sources','status','failed_stage','reason','proxy_checks','registered_environments') if k in receipt}
report.update(error_excerpt=errors[-10:],owned_install_processes=active,
              arc_vexa_directory_exists=prefix.exists(),python_exists=(prefix/'bin/python').is_file(),
              conda_history_exists=(prefix/'conda-meta/history').is_file(),cached_packages=cached[:15],
              source_revision=(root/'REVISION').read_text().strip(),npu_tests_run=False)
state=root/'.arcvexa/conda.json'
if state.is_file(): report['environment']=json.loads(state.read_text())
print(json.dumps(report))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；仅接受空对象，默认只读检查')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    def inspect(host):
        p=subprocess.run([context['ssh'],'-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                          '-o','ConnectTimeout=12','root@'+host,'python3 -B -'],input=REMOTE.encode(),
                         env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
        assert p.returncode==0,'read_only_inspection_failed'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts=list(pool.map(inspect,HOSTS))
    wheelhouse=Path(context['source'])/'.arcvexa/wheelhouse/py312-aarch64'
    wheels=[dict(filename=p.name,size=p.stat().st_size) for p in wheelhouse.glob('*.whl')]
    result=dict(inspection_complete=True,read_only=True,hosts=hosts,pc_cached_wheels=wheels,npu_tests_run=False)
    (base/'ep64-deploy-inspection.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__': main()
