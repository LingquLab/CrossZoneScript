"""Rebuild the existing minimal TileXR RDMA example, without running it.

Pinned runtime0797410 supplies both host and device ABI. Only the existing
two-rank bench target is built. The global experiment guard serializes this
preparation after the currently authorized DeepEP device case.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tarfile
import uuid

from coordinator import wait_then_run
from prepare import git_archive, merge_archive


REVISION = '0797410beab1da40800611affc9c512cd42525ba'
REMOTE = r'''
import pathlib,json,os,subprocess,hashlib,re
root=pathlib.Path(ROOT);source=root/'source';build=root/'runtime-build';install=root/'install';example=root/'example-build';cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve()
env=dict(os.environ)
for key in ['PATH','LD_LIBRARY_PATH','PYTHONPATH']:
 if key in env:env[key]=':'.join(s for s in env[key].split(':') if '9.2' not in s)
prefix=['bash','--noprofile','--norc','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && exec "$@"','bash']
commands=[['cmake','-S',str(source),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(install),'-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_COLLECTIVES=OFF','-DTILEXR_BUILD_DIAGNOSTICS=OFF','-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_TESTS=OFF','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_RDMA=ON'],['cmake','--build',str(build),'--target','tile-comm','-j','8'],['cmake','--install',str(build)],['cmake','-S',str(source/'tools/rdma_compare'),'-B',str(example),'-DCMAKE_BUILD_TYPE=Release','-DTILEXR_ROOT='+str(source),'-DTILEXR_INSTALL='+str(install),'-DTILEXR_RDMA_PROFILE=OFF','-DBISHENG='+str(cann/'tools/bisheng_compiler/bin/bisheng')],['cmake','--build',str(example),'--target','bench','-j','4']]
exits=[]
with (root/'build.log').open('w') as log:
 for argv in commands:
  p=subprocess.run(prefix+argv,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=500);exits.append(p.returncode)
  if p.returncode:break
result={'source_revision':REVISION,'root':str(root),'CANN_root':str(cann),'command_exit_codes':exits,'new_device_launch':False}
if exits==[0]*5:
 cache=(build/'CMakeCache.txt').read_text();required={k:bool(re.search(r'^'+k+r':(?:INTERNAL|BOOL)=1$',cache,re.M)) for k in ['TILEXR_HAVE_IBVERBS_HEADER','TILEXR_HAVE_IBV_EXTEND_HEADER']}
 assert all(required.values()),'Runtime compiled without required direct RDMA provider: '+str(required)
 example_cache=(example/'CMakeCache.txt').read_text();assert str(cann/'tools/bisheng_compiler/bin/bisheng') in example_cache
 env['LD_LIBRARY_PATH']=':'.join([str(install/'lib'),str(install/'lib64'),str(cann/'lib64'),str(cann/'x86_64-linux/lib64'),'/usr/local/Ascend/driver/lib64/driver','/usr/local/Ascend/driver/lib64/common',env.get('LD_LIBRARY_PATH','')])
 bench=example/'bench';kernel=example/'bench_kernel.o';describe=[]
 for rank in [0,1]:
  p=subprocess.run(prefix+[str(bench),str(rank),'0','512','1','0','0',str(kernel),'--describe','1'],env=env,capture_output=True,text=True,timeout=20);assert p.returncode==0,'CPU-only --describe failed: '+p.stderr[-300:];describe.append({'rank':rank,'exit':p.returncode,'stdout':p.stdout})
 p=subprocess.run(prefix+['ldd',str(bench)],env=env,capture_output=True,text=True,timeout=20);assert p.returncode==0 and 'not found' not in p.stdout and '9.2' not in p.stdout,'Example link closure unresolved or old9.2'
 assert str(install) in p.stdout,'bench did not resolve freshly rebuilt TileXR runtime'
 libs=[q for q in install.glob('lib*/libtile-comm.so*') if q.is_file()];assert libs
 for lib in libs:
  r=subprocess.run(prefix+['ldd',str(lib)],env=env,capture_output=True,text=True,timeout=20);assert r.returncode==0 and 'not found' not in r.stdout and '9.2' not in r.stdout,'Runtime dependencies unresolved or old9.2';(root/'runtime-ldd.txt').write_text(r.stdout)
 (root/'bench-ldd.txt').write_text(p.stdout)
 result.update(status='FRESH_CANN93_RDMA_EXAMPLE_BUILD_PASS',provider_macros=required,describe=describe,runtime_libraries=[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in libs],bench=str(bench),bench_sha256=hashlib.sha256(bench.read_bytes()).hexdigest(),kernel=str(kernel),kernel_sha256=hashlib.sha256(kernel.read_bytes()).hexdigest(),environment={'LD_LIBRARY_PATH':env['LD_LIBRARY_PATH']})
else:
 lines=(root/'build.log').read_text(errors='replace').splitlines();matches=[{'line':i+1,'text':s[:400]} for i,s in enumerate(lines) if re.search(r'CMake Error|fatal error:|error:|FAILED:',s)];result.update(status='BUILD_FAILED',first_error=matches[0] if matches else {'text':'See retained build.log'})
(root/'rdma-build-receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def main():
    base = Path.cwd()
    assert base.name == 'b62d45ee-064f-4028-a400-c89df48a7829'
    loc = json.loads((base / 'cann93-deepep-series-location.json').read_text())
    series = Path(loc['archive'])
    policy = json.loads((series / 'authorization-and-policy.json').read_text())
    assert policy['TileXR_enabled'] is False and policy['TileXR_RDMA_minimal_probe_enabled'] is True
    archive = series / 'tilexr-minimal-rdma'
    module = runpy.run_path(str(base / 'productfa10-performance-driver.py'))
    deployment = {r['host']: r['result'] for r in json.loads((series / 'monitor-deployment.json').read_text())}
    token = uuid.uuid4().hex[:8]
    with (archive / ('git-' + token + '.log')).open('w') as log:
        repo = archive / 'runtime.git'
        source = git_archive(repo, 'https://github.com/LingquLab/TileXR.git', REVISION, log)
        deps = []
        for name, url in [('spdlog', 'https://github.com/gabime/spdlog.git'),
                          ('picojson', 'https://github.com/kazuho/picojson.git')]:
            raw = subprocess.check_output(['git', '--git-dir', str(repo), 'ls-tree', REVISION,
                                           '3rdparty/' + name], timeout=20).decode().split()
            assert raw[0] == '160000' and raw[1] == 'commit'
            deps.append(('3rdparty/' + name, git_archive(archive / (name + '.git'), url, raw[2], log)))
        bundle = archive / ('runtime-source-' + token + '.tar.gz')
        merge_archive(bundle, [('', source)] + deps)
    root = '/root/deepep-build-validation/' + loc['series'] + '-minimal-rdma-' + token
    nonce = uuid.uuid4().hex
    configs, agents = {}, {}
    for host in module['HOSTS']:
        module['remote'](host, 'import pathlib,json\np=pathlib.Path(' + repr(root) +
                         ");p.mkdir();(p/'source').mkdir();print(json.dumps({'created':str(p)}))", 30)
        with bundle.open('rb') as f:
            p = subprocess.run(module['PRE'] + ['root@' + host, 'tar', '-xzf', '-', '--no-same-owner',
                                               '-C', root + '/source'], stdin=f, capture_output=True, timeout=90)
        assert p.returncode == 0
        worker = 'ROOT=' + repr(root) + '\nREVISION=' + repr(REVISION) + '\n' + REMOTE
        compile(worker, 'minimal-rdma-build-worker', 'exec')
        code = ('import pathlib,json\np=pathlib.Path(' + repr(root) +
                ")/'build-worker.py';p.write_text(" + repr(worker) +
                ",encoding='utf-8');print(json.dumps({'prepared':True}))")
        module['remote'](host, code, 30)
        dep = deployment[host]
        configs[host] = dict(argv=[dep['agent_python'], root + '/build-worker.py'],
                             agent_python=dep['agent_python'], cwd=root, environment={}, nonce=nonce,
                             evidence_root=root + '/guard', launch_ledger=root + '/build-launch-once.json',
                             launcher_timeout=1400, run_interval=2, probe_budget=8,
                             heartbeat_timeout=8, term_grace=3)
        agents[host] = dep['guard']
    local = archive / ('build-' + token)
    execution = wait_then_run(module['PRE'], module['HOSTS'], agents, configs, local,
                              base / 'cann93-deepep-experiment.lock', wait_seconds=900)
    results = []
    for host in module['HOSTS']:
        code = ('import pathlib,json\np=pathlib.Path(' + repr(root) +
                ")/'rdma-build-receipt.json';print(p.read_text() if p.is_file() else "
                "json.dumps({'status':'NO_BUILD_RECEIPT'}))")
        results.append(dict(host=host, result=module['remote'](host, code, 30)))
    full = dict(execution=execution, hosts=results, root=root, source_revision=REVISION,
                bundle_sha256=hashlib.sha256(bundle.read_bytes()).hexdigest())
    (archive / 'fresh-cann93-example-build.json').write_text(json.dumps(full, indent=2))
    summary = dict(status='EXAMPLE_BUILD_ACCEPTED' if execution['process_execution_accepted'] and
                   all(h['result']['status'] == 'FRESH_CANN93_RDMA_EXAMPLE_BUILD_PASS' for h in results)
                   else 'EXAMPLE_BUILD_NOT_ACCEPTED',
                   execution_status=execution['status'], reason=execution.get('reason'),
                   hosts=[dict(host=h['host'], status=h['result']['status'],
                               first_error=h['result'].get('first_error'),
                               provider=h['result'].get('provider_macros')) for h in results],
                   source_revision=REVISION, new_RDMA_device_launch=False,
                   TileXR_EP32_BS32_enabled=False, archive=str(archive))
    text = json.dumps(summary)
    assert len(text.encode()) < 2600
    print(text)


if __name__ == '__main__':
    main()
