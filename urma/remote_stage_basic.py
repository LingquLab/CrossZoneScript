"""导出或部署固定版本的基础测试产物；只做文件、依赖和 dry-run 检查。"""
import hashlib
import json
from pathlib import Path
import subprocess
import shutil
import sys

CONTAINER = 'deepep_test_zzy'


def command(argv, timeout=20, source=None):
    p = subprocess.run(argv, input=source, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        logs = Path('/tmp/tilexr-basic-cluster-86d5-' + CONFIG['revision'][:12])
        (logs / 'failed-command.log').write_text(p.stdout + p.stderr)
        raise RuntimeError('COMMAND_FAILED')
    return p.stdout


EXPORT = r'''
import hashlib,json,pathlib,tarfile
root=pathlib.Path(ROOT)
ready=json.loads((root/'prepare-report.json').read_text())
assert ready.get('runtime','container')==RUNTIME
assert ready['status']=='PASS' and ready['verified_revision']==REVISION
assert ready['rounds']==({'warmup':10,'samples':10} if SUITE=='burst' else {'warmup':5,'samples':5})
assert ready['base_cases']==(8 if SUITE=='burst' else 72)
out=root/'cluster-bundle.tar.gz'
with tarfile.open(out,'w:gz',dereference=True) as archive:
    names=['install','build/urma_sgl/urma_bench','build/urma_sgl/urma_coalesce_kernel.o',
                 'source/tools/urma_coalesce_bench/run.py','source/tools/urma_coalesce_bench/run_dispatch.py',
                 'source/tools/urma_coalesce_bench/DISPATCH_TESTING.md']
    if SUITE=='burst':names=names[:4]+['source/tools/urma_coalesce_bench/run_stage_merge.py']
    if FULL_SOURCE:names=names[:3]+['source']
    for name in names:
        archive.add(root/name,arcname=name,filter=lambda item:None if '__pycache__' in pathlib.PurePosixPath(item.name).parts or item.name.endswith('.pyc') else item)
    nightly=root/'source/tools/urma_coalesce_bench/run_dispatch_nightly.py'
    if nightly.is_file() and not FULL_SOURCE:archive.add(nightly,arcname='source/tools/urma_coalesce_bench/run_dispatch_nightly.py')
    if RUNTIME!='host':archive.add('/workspace/tilexr-env-86d5-q66rqjah/lib/libibv_extend.so.4',arcname='lib/libibv_extend.so.4')
print(json.dumps({'sha256':hashlib.sha256(out.read_bytes()).hexdigest(),'bytes':out.stat().st_size,'artifacts':ready['artifacts']}))
'''

PREPARE = r'''
import hashlib,json,os,pathlib,subprocess,tarfile
root=pathlib.Path(ROOT)
bundle=root/'cluster-bundle.tar.gz'
assert hashlib.sha256(bundle.read_bytes()).hexdigest()==SHA256
assert pathlib.Path('/usr/local/Ascend/cann-9.3.0/set_env.sh').is_file()
assert all(os.access('/dev/davinci'+str(i),os.R_OK|os.W_OK) for i in range(8))
assert os.access('/dev/uburma',os.R_OK|os.W_OK)
with tarfile.open(bundle) as archive:
    if hasattr(tarfile,'data_filter'):archive.extractall(root,filter='data')
    else:
        for member in archive.getmembers():
            name=pathlib.PurePosixPath(member.name)
            assert not name.is_absolute() and '..' not in name.parts and (member.isfile() or member.isdir()),'UNSAFE_ARCHIVE'
        archive.extractall(root)
if FULL_SOURCE:
    for name in ('CMakeLists.txt','tools/urma_coalesce_bench/host/main.cpp','tools/urma_coalesce_bench/device/bench.cpp','3rdparty/spdlog/include/spdlog/spdlog.h','3rdparty/picojson/picojson.h'):
        assert (root/'source'/name).is_file(),'FULL_SOURCE_MISSING: '+name
for item in ARTIFACTS:
    file=root/'build/urma_sgl'/item['name']
    assert hashlib.sha256(file.read_bytes()).hexdigest()==item['sha256']
setup=root/'env.sh'
setup.write_text('#!/usr/bin/env bash\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport ASCEND_OPP_PATH="$ASCEND_HOME_PATH/opp"\nexport ASCEND_DRIVER_PATH=/usr/local/Ascend/driver\nexport TILEXR_INSTALL='+str(root/'install')+'\nexport LD_LIBRARY_PATH="'+str(root/'lib')+':/usr/lib64:$TILEXR_INSTALL/lib:$TILEXR_INSTALL/lib64:$ASCEND_DRIVER_PATH/lib64/driver:$ASCEND_DRIVER_PATH/lib64/common:$ASCEND_HOME_PATH/lib64:$ASCEND_HOME_PATH/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}"\n')
launch=root/'run-base.sh'
launch.write_text('#!/usr/bin/env bash\nset -e\nsource '+str(setup)+'\nexport NODE_INDEX='+str(NODE)+'\nexport BOOTSTRAP_IPV4='+SEED+'\nexec python3 '+str(root/'source/tools/urma_coalesce_bench/run_dispatch.py')+' --build '+str(root/'build/urma_sgl')+' --output '+str(root/'results/base')+' --nodes 8 --node-index "$NODE_INDEX" --comm-ip "$BOOTSTRAP_IPV4" --port 28700 "$@"\n')
launch.chmod(0o700)
report={'full_source':FULL_SOURCE,'runtime':RUNTIME,'revision':REVISION,'node':NODE,'status':'FAIL','root':str(root),'npu_test_run':False,'occupancy_checked':False}
def run(name,code,timeout=20):
    p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1\n'+code,'check',str(setup)],capture_output=True,text=True,timeout=timeout)
    (root/(name+'.log')).write_text(p.stdout+p.stderr)
    assert p.returncode==0
    return p.stdout
versions={}
for path in (pathlib.Path('/usr/local/Ascend/cann-9.3.0/aarch64-linux/ascend_toolkit_install.info'),pathlib.Path('/usr/local/Ascend/driver/version.info')):
    versions[str(path)]=[line.strip() for line in path.read_text().splitlines() if '=' in line and line.split('=',1)[0].strip().lower() in ('version','innerversion')]
assert versions['/usr/local/Ascend/cann-9.3.0/aarch64-linux/ascend_toolkit_install.info']==['version=9.3.0','innerversion=V100R001C13B076']
assert versions['/usr/local/Ascend/driver/version.info']==['Version=26.3.0.b061','Innerversion=V100R001C12SPC200B223']
linked=run('runtime-dependencies','ldd '+str(root/'build/urma_sgl/urma_bench'))
assert 'not found' not in linked
provider=run('provider-dependencies','ldd /usr/lib64/libhrn5.so')
assert 'not found' not in provider
if SUITE=='burst':
    launch.write_text('#!/usr/bin/env bash\nset -e\nsource '+str(setup)+'\nexec python3 '+str(root/'source/tools/urma_coalesce_bench/run_stage_merge.py')+' --burst-ready --build '+str(root/'build/urma_sgl')+' --output '+str(root/'results/burst')+' --node-index '+str(NODE)+' --comm-ip '+SEED+' \"$@\"\n')
text=run('matrix-dry-run','bash '+str(launch)+' --dry-run')
matrix=[json.loads(line) for line in text.splitlines()]
if SUITE=='burst':
    assert len(matrix)==1 and matrix[0]['cases']==8
else:
    assert len(matrix)==2 and all(len(row['cases'])==36 for row in matrix)
    assert {case['row_bytes'] for row in matrix for case in row['cases']}=={5120,5280,10240}
    assert all(case['direction']=='write' for row in matrix for case in row['cases'])
report.update(status='PASS',base_cases=8 if SUITE=='burst' else 72,
              rounds={'warmup':10,'samples':10} if SUITE=='burst' else {'warmup':5,'samples':5},artifacts=ARTIFACTS,
              launcher=str(launch),runtime_dependencies_ok=True,provider_dependencies_ok=True)
(root/'cluster-ready-node.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''


def main():
    revision = CONFIG['revision']
    runtime=CONFIG.get('runtime','container');assert runtime in ('host','container')
    root = ((CONFIG.get('root_prefix') or '/tmp/tilexr-native-86d5-') if runtime=='host' else '/workspace/tilexr-dispatch-86d5-') + revision[:12]
    def target_python(source,timeout):
        return command([sys.executable,'-'] if runtime=='host' else ['docker','exec','-i',CONTAINER,'python3','-'],timeout,source)
    host_root = Path('/tmp/tilexr-basic-cluster-86d5-' + revision[:12])
    host_root.mkdir(mode=0o700, exist_ok=True)
    report = dict(runtime=runtime,revision=revision, node=CONFIG['node'], action=CONFIG['action'], status='FAIL', npu_test_run=False)
    try:
        if CONFIG['action'] == 'export':
            body = 'FULL_SOURCE='+repr(CONFIG.get('full_source',False))+'\nRUNTIME='+repr(runtime)+'\nSUITE='+repr(CONFIG.get('suite','dispatch'))+'\nROOT=' + repr(root) + '\nREVISION=' + repr(revision) + '\n' + EXPORT
            data = json.loads(target_python(body,60))
            if runtime=='host':shutil.copyfile(root+'/cluster-bundle.tar.gz',host_root/'cluster-bundle.tar.gz')
            else:command(['docker','cp',CONTAINER+':'+root+'/cluster-bundle.tar.gz',str(host_root/'cluster-bundle.tar.gz')],60)
            assert hashlib.sha256((host_root / 'cluster-bundle.tar.gz').read_bytes()).hexdigest() == data['sha256']
            report.update(data, status='PASS')
        elif CONFIG['action'] == 'mkdir':
            report['status'] = 'PASS'
        elif CONFIG['action'] == 'prepare':
            assert hashlib.sha256((host_root / 'cluster-bundle.tar.gz').read_bytes()).hexdigest() == CONFIG['sha256']
            if runtime=='host':
                Path(root).mkdir(parents=True,exist_ok=True);shutil.copyfile(host_root/'cluster-bundle.tar.gz',root+'/cluster-bundle.tar.gz')
            else:
                command(['docker','exec',CONTAINER,'mkdir','-p',root])
                command(['docker','cp',str(host_root/'cluster-bundle.tar.gz'),CONTAINER+':'+root+'/cluster-bundle.tar.gz'],60)
            body = 'FULL_SOURCE='+repr(CONFIG.get('full_source',False))+'\nRUNTIME='+repr(runtime)+'\nSUITE='+repr(CONFIG.get('suite','dispatch'))+'\nROOT=' + repr(root) + '\nREVISION=' + repr(revision) + '\nNODE=' + repr(CONFIG['node']) + '\nSEED=' + repr(CONFIG['seed']) + '\nSHA256=' + repr(CONFIG['sha256']) + '\nARTIFACTS=' + repr(CONFIG['artifacts']) + '\n' + PREPARE
            report.update(json.loads(target_python(body,90)))
    except (AssertionError, OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.update(error_type=type(exc).__name__)
    (host_root / (CONFIG['action'] + '-report.json')).write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


main()
