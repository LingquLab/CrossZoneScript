"""只读核对ArcVexa smoke的解释器、SDK与已安装库，同时分析已保存Clos日志。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import path_inspect

REMOTE=r'''import importlib.util,json,os,pathlib,shlex,subprocess
root=pathlib.Path('/home/c00996840/ai/ArcVexa');prefix=pathlib.Path(json.loads((root/'.arcvexa/conda.json').read_text())['prefix'])
site=json.loads((root/'.arcvexa/site.json').read_text()) if (root/'.arcvexa/site.json').is_file() else {}
paths={key:value for key,value in site.items() if key.startswith('ARCVEXA_') and any(key.endswith(suffix) for suffix in ['_SOURCE','_PYTHON','_CANN_HOME','_API_PREFIX'])}
installed={}
for name in ['mc2','tilexr','deepep-lueelu','deepep-ascend']:
 p=root/'.arcvexa/installed'/(name+'.json')
 if p.is_file():
  try:d=json.loads(p.read_text());installed[name]={k:d.get(k) for k in ['python','cann','source','api_prefix','build']}
  except ValueError:installed[name]={'invalid_json':True}
probe=r''' + '"""' + r'''import importlib.util,importlib.metadata as metadata,json,sys
result=dict(python=sys.executable,versions={},modules={})
for name in ['numpy','torch','torch-npu']:
 try:result['versions'][name]=metadata.version(name)
 except metadata.PackageNotFoundError:pass
for name in ['torch','torch_npu','tilexr_moonep','deep_ep']:
 try:
  spec=importlib.util.find_spec(name);result['modules'][name]=spec.origin if spec else None
 except Exception as error:result['modules'][name]=type(error).__name__
try:
 import torch,torch_npu
 result['mc2_apis']={name:callable(getattr(torch_npu,name,None)) for name in ['npu_moe_distribute_dispatch_v2','npu_moe_distribute_combine_v2']}
except Exception as error:result['import_error']=type(error).__name__+': '+str(error)[:300]
print(json.dumps(result))
''' + '"""' + r'''
shell='set -e; source /usr/local/Ascend/cann-9.2.0/set_env.sh; export LD_LIBRARY_PATH='+str(prefix)+'/lib:${LD_LIBRARY_PATH:-}; exec '+shlex.join([str(prefix/'bin/python'),'-B','-c',probe])
p=subprocess.run(['bash','-c',shell],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
log=root/'run/experiments/a5-ep16-clos-20261207/sdk-inspection.log';log.write_bytes(p.stdout+p.stderr)
try:sdk=json.loads(p.stdout.decode().splitlines()[-1])
except (ValueError,IndexError):sdk={'inspection_exit_code':p.returncode,'see_saved_log':True}
tileprefix=pathlib.Path(paths.get('ARCVEXA_TILEXR_API_PREFIX') or (installed.get('tilexr') or {}).get('api_prefix') or root/'.arcvexa/install/tilexr-api')
sources=[]
for p in [root/'third_party/TileXR',root/'.arcvexa/sources/tilexr']:
 if p.is_dir():sources.append(dict(path=str(p),python_facade=(p/'integrations/moonep_torch/tilexr_moonep/__init__.py').is_file()))
libs=[str(p) for p in tileprefix.glob('lib*/*.so*')] if tileprefix.is_dir() else []
report=dict(host=__import__('socket').gethostname(),revision=(root/'REVISION').read_text().strip(),paths=paths,installed=installed,sdk=sdk,
            tilexr_prefix=str(tileprefix),tilexr_libraries=libs[:18],tilexr_sources=sources,npu_tests_started=False)
(root/'run/experiments/a5-ep16-clos-20261207/sdk-inspection.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={}
    path_inspect.main()
    base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    compile(REMOTE,'sdk_remote','exec')
    def inspect(host):
        p=subprocess.run([context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                          '-o','ConnectTimeout=10','root@'+host,'python3 -'],input=REMOTE.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=85)
        (base/('a5-sdk-'+host+'.log')).write_bytes(p.stdout+p.stderr)
        assert p.returncode==0,'sdk_inspection_failed'
        return dict(host_ip=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:reports=list(pool.map(inspect,context['hosts']))
    result=dict(phase='platform_smoke_preflight',hosts=reports,npu_tests_started=False)
    (base/'a5-smoke-preflight.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,ensure_ascii=True))

if __name__=='__main__':main()
