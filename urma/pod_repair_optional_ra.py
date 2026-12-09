"""按用户批准修复测试目录内SDK副本，重建同步并核验；不运行NPU。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r"""
import concurrent.futures,difflib,hashlib,json,pathlib,re,shutil,subprocess,sys,time
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
assert not (state/'nightly-suite.active.json').exists(),'ACTIVE_CONTROLLER'
assert not (root/'short-watch/active.lock').exists(),'ACTIVE_WATCHER'
cfg=json.loads((root/'cluster.json').read_text())
assert cfg['deployment_id']=='aa0d7170b1ba86bc9cb91227b8d059af097e4f0e5b750d9ff47d1cd4ecbf1c29','UNEXPECTED_DEPLOYMENT'
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
current=ready/'current-run.json'
if current.is_file():
 run=json.loads(current.read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
 old=state/('dispatch-nightly-'+run+'-d')/'summary.json'
 data=json.loads(old.read_text());assert len(data['cleanup'])==8 and all(n.get('owned_remaining')==0 and n['status']=='PASS' for n in data['cleanup'])
backup=root/'compat-ra-backup';backup.mkdir(exist_ok=True)
assert not (backup/'repair.json').exists(),'READ_SAVED_REPAIR_BEFORE_REPLAY'
report=dict(status='RUNNING',previous_deployment_id=cfg['deployment_id'],npu_test_run=False,steps=[])
def save():
 p=backup/'repair.tmp';p.write_text(json.dumps(report,indent=2));p.replace(backup/'repair.json')
def marker():
 (root/'NEEDS_SYNC.json').write_text(json.dumps({'reason':'APPROVED_SDK_COMPAT_REPAIR_IN_PROGRESS'}))
def step(name,argv,envfile=None,timeout=360):
 report['active_stage']=name;save()
 if envfile:argv=['bash','-c','source "$1"; shift; exec "$@"','repair',str(envfile),*argv]
 with (backup/(name+'.log')).open('w') as log:p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
 report['steps'].append({'name':name,'exit':p.returncode});save()
 assert p.returncode==0,'REPAIR_STEP_FAILED: '+name
try:
 marker();save()
 for name,body in CONTROLLERS.items():
  p=root/'controller'/name;(backup/(name+'.before')).write_bytes(p.read_bytes());p.write_text(body)
 sys.path.insert(0,str(root/'controller'))
 from cluster_handoff import Cluster
 cluster=Cluster(root)
 cmake='/usr/bin/cmake'
 probe_source='#include "udma/tilexr_hccp_loader.h"\n#include <iostream>\nint main(){TileXR::TileXRHccpLoader l;int r=l.Load();if(r!=0)return 2;l.Unload();std::cout<<"SDK_LOADER_PASS\\n";return 0;}\n'
 for suite in ('dispatch','burst'):
  revision,native=cluster.native(suite);source=native/'source/src/comm/udma/tilexr_hccp_loader.cpp'
  original=source.read_text();patched=original
  for symbol in ('RaCtxQpBind','RaCtxQpUnbind'):
   pattern=r'    ret \|= LoadSymbol\(raHandle_, '+symbol+r', [^\n]+;'
   found=re.findall(pattern,patched);assert len(found)==1,'UNEXPECTED_LOADER_SOURCE'
   patched=patched.replace(found[0],found[0].replace('ret |= LoadSymbol','(void)LoadSymbol'))
   for p in (native/'source/src/comm/udma').rglob('*'):
    if p.is_file() and p.suffix in ('.cpp','.h') and p!=source and p.name!='tilexr_hccp_loader.h':
     assert symbol not in p.read_text(),'INTERFACE_HAS_CALLERS'
  (backup/(suite+'-loader.before.cpp')).write_text(original)
  (backup/(suite+'-loader.patch')).write_text(''.join(difflib.unified_diff(original.splitlines(True),patched.splitlines(True),fromfile='before',tofile='approved-test-copy')))
  shutil.copytree(native/'install',backup/(suite+'-install-before'),symlinks=True)
  source.write_text(patched)
  env=native/'env.sh';build=native/'build/sdk'
  step(suite+'-sdk-configure',[cmake,'-S',str(native/'source'),'-B',str(build),'-DCMAKE_INSTALL_PREFIX='+str(native/'install'),'-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_EP=OFF','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_DIAGNOSTICS=ON','-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950'],env,90)
  step(suite+'-sdk-build',[cmake,'--build',str(build),'-j','4'],env,360)
  step(suite+'-sdk-install',[cmake,'--install',str(build)],env,45)
  report['steps'].append(cluster.rebuild(suite));save()
  probe=backup/(suite+'-loader-check.cpp');probe.write_text(probe_source)
  libs=list((native/'install').rglob('libtile-comm.so'));assert len(libs)==1
  executable=backup/(suite+'-loader-check')
  step(suite+'-loader-check-build',['g++','-std=c++17','-I'+str(native/'source/src/comm'),str(probe),str(libs[0]),'-Wl,-rpath,'+str(libs[0].parent),'-o',str(executable)],env,45)
  step(suite+'-loader-check',[str(executable)],env,30)
 # 两套SDK都重建成功后再同步；异常时保留NEEDS_SYNC，禁止启动混合版本。
 for suite in ('dispatch','burst'):
  report['active_stage']='deploy-'+suite;save();report['steps'].append(cluster.deploy(suite));marker();save()
 report['active_stage']='eight-node-loader-check';save()
 def verify(node):
  source=r'''import hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT);rows=[]
for suite,revision in SOURCES.items():
 native=root/'suites'/revision[:12]
 for item in SDK_HASHES[suite]:assert hashlib.sha256((native/item['path']).read_bytes()).hexdigest()==item['sha256']
 probe=root/('verify-loader-'+suite+'.cpp');probe.write_text(PROBE_SOURCE)
 libraries=list((native/'install').rglob('libtile-comm.so'));assert len(libraries)==1
 binary=root/('verify-loader-'+suite)
 command=['g++','-std=c++17','-I'+str(native/'source/src/comm'),str(probe),str(libraries[0]),'-Wl,-rpath,'+str(libraries[0].parent),'-o',str(binary)]
 for phase,argv in [('compile',command),('load',[str(binary)])]:
  p=subprocess.run(['bash','-c','source "$1"; shift; exec "$@"','check',str(native/'env.sh'),*argv],capture_output=True,text=True,timeout=45)
  (root/('verify-loader-'+suite+'-'+phase+'.log')).write_text(p.stdout+p.stderr)
  assert p.returncode==0 and (phase=='compile' or 'SDK_LOADER_PASS' in p.stdout)
 rows.append({'suite':suite,'loader_check':'PASS','sdk_hashes':'PASS'})
print(json.dumps({'node':NODE,'status':'PASS','suites':rows,'npu_test_run':False}))
'''
  fields=dict(ROOT=str(root),NODE=node,SOURCES={'dispatch':cfg['revision'],'burst':cfg['burst_revision']},SDK_HASHES=cluster.config['sdk_artifacts'],PROBE_SOURCE=probe_source)
  return cluster.transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+source,190,'verify-sdk')
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['nodes']=list(pool.map(verify,range(8)))
 assert all(n.get('status')=='PASS' and n.get('transport_exit')==0 for n in report['nodes']),'SDK_VALIDATION_FAILED'
 report['check']=cluster.check();assert report['check']['status']=='PASS'
 if current.is_file():current.rename(backup/'previous-current-run.json')
 report.update(status='REPAIRED_PAUSED',deployment_id=cluster.config['deployment_id'],active_stage='complete')
 (root/'SDK_COMPATIBILITY.json').write_text(json.dumps(report,indent=2))
 (root/'SDK_COMPATIBILITY.md').write_text('本测试目录内两套SDK经用户批准，将无调用点的RaCtxQpBind/Unbind改为可选加载。系统CANN、驱动和正式仓库未改。原文件、安装目录、补丁及CPU加载检查在compat-ra-backup；实际NPU通信尚待新部署验证。逐例启动前核验SDK散列，禁止混用旧部署结果。\n')
 (root/'NEEDS_SYNC.json').unlink(missing_ok=True)
except Exception as exc:
 marker();report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:180])
finally:save()
print(json.dumps(report))
"""


def main(args):
    work=Path.cwd()/'approved-sdk-compat-repair'
    files={name:Path(__file__).with_name(name).read_text() for name in ('cluster_handoff.py','pod_run_dispatch_nightly.py','remote_dispatch_control.py')}
    transport=PodTransport(args,work)
    result=transport.call(0,'CONTROLLERS='+repr(files)+'\n'+REMOTE,1700,'repair')
    (work/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if result.get('status')=='REPAIRED_PAUSED' and result.get('transport_exit')==0 else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
