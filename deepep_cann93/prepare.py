"""Build fresh exact DeepEP wheels with CANN9.3, without invoking any device.

Uses the existing green deployment SSH credentials and pinned Git sources.
Existing SHMEM is an explicitly recorded external ABI dependency, not rebuilt
or relabelled. Candidate source and all shared installations remain unchanged.
"""
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import uuid

from coordinator import wait_then_run


REVISIONS = [
    ('2609', '2609f150a05239855738bdce48bc07e73ba44c64'),
    ('807', '807f9349393606511390db7a35f004517ab34116'),
    ('2dac', '2dac8205db33a5c8dec778db4982f041ad429014'),
]
DEPS = [
    ('third-party/deep_jit', 'https://github.com/deepseek-ai/DeepJIT.git',
     '65f513952b8771408a19202f65e36398522db6db'),
    ('third-party/fmt', 'https://github.com/fmtlib/fmt.git',
     '40626af88bd7df9a5fb80be7b25ac85b122d6c21'),
]


def git_archive(directory, url, revision, log):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
    if not (directory / 'HEAD').exists():
        subprocess.run(['git', 'init', '--bare', str(directory)],
                       stdout=log, stderr=log, check=True, timeout=30, env=env)
    command = ['git', '--git-dir', str(directory)]
    subprocess.run(command + ['fetch', '--depth=1', url, revision],
                   stdout=log, stderr=log, check=True, timeout=150, env=env)
    actual = subprocess.check_output(command + ['rev-parse', revision], timeout=30).decode().strip()
    assert actual == revision
    return subprocess.check_output(command + ['archive', '--format=tar', revision], timeout=90)


def merge_archive(output, sources):
    with tarfile.open(output, 'w:gz') as dest:
        for prefix, data in sources:
            with tarfile.open(fileobj=io.BytesIO(data)) as source:
                for member in source:
                    path = Path(member.name)
                    assert not path.is_absolute() and '..' not in path.parts
                    assert member.isfile() or member.isdir(), 'Git archive contains links'
                    member.name = '/'.join(filter(None, [prefix, member.name]))
                    dest.addfile(member, source.extractfile(member) if member.isfile() else None)


# This worker runs with stdlib Python only. The build subprocess receives the
# explicit vendor setup and the actual Torch library paths, without importing
# torch_npu or creating a Session in the preparation phase.
REMOTE_BUILD = r'''
import pathlib,json,os,subprocess,hashlib,zipfile,re,shutil
root=pathlib.Path(ROOT);source=root/'source';runtime=root/'runtime';runtime.mkdir()
home=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve()
setup=home/'set_env.sh'
if not setup.is_file():setup=pathlib.Path('/usr/local/Ascend/ascend-toolkit/set_env.sh')
assert home.is_dir() and setup.is_file()
py='/home/z00825995/envs/py311_zzh/bin/python'
sdk=pathlib.Path('/home/z00825995/DeepEP-private/third-party/shmem/install/shmem')
sdk_lib=sdk/'lib/libshmem.so';sdk_before=hashlib.sha256(sdk_lib.read_bytes()).hexdigest()
env=dict(os.environ)
for k in list(env):
 if k.startswith('DEEPEP_') and k!='DEEPEP_CANN93_EXPERIMENT' or k in ['ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES']:env.pop(k,None)
for k in ['PATH','LD_LIBRARY_PATH','PYTHONPATH']:
 if k in env:env[k]=':'.join(s for s in env[k].split(':') if '9.2' not in s)
env.update(SHMEM_ROOT=str(sdk),DEEPEP_NPU_ARCH='Ascend950',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_BUILD_TYPE='Release',MAX_JOBS='8',PYTHONDONTWRITEBYTECODE='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0')
probe=r"""import importlib.util,pathlib,json,os,subprocess
root=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve();home=pathlib.Path(os.environ['ASCEND_HOME_PATH']).resolve();assert home==root or root in home.parents
dirs=[str(pathlib.Path(next(iter(importlib.util.find_spec(p).submodule_search_locations)))/'lib') for p in ['torch','torch_npu']]
env=dict(os.environ);env['LD_LIBRARY_PATH']=':'.join(dirs+[os.environ['SHMEM_ROOT']+'/lib',env.get('LD_LIBRARY_PATH','')])
lib=pathlib.Path(dirs[1])/'libtorch_npu.so';r=subprocess.run(['ldd',str(lib)],capture_output=True,text=True,timeout=20,env=env)
missing=[s.strip() for s in r.stdout.splitlines() if 'not found' in s];old=[s.strip() for s in r.stdout.splitlines() if '9.2' in s]
print(json.dumps({'torch_library_dirs':dirs,'missing_libraries':missing,'old9_2_resolutions':old,'ldd_exit':r.returncode,'ASCEND_HOME_PATH':str(home)}))
"""
prefix=['bash','--noprofile','--norc','-c','source "$1" >/dev/null 2>&1 && shift && exec "$@"','bash',str(setup)]
r=subprocess.run(prefix+[py,'-'],input=probe,capture_output=True,text=True,env=env,timeout=45)
if r.returncode:raise RuntimeError('Loader preparation failed: '+r.stderr[-500:])
loader=json.loads(r.stdout);(root/'loader-proof.json').write_text(json.dumps(loader,indent=2))
assert loader['ldd_exit']==0 and not loader['missing_libraries'] and not loader['old9_2_resolutions'],'Explicit Torch paths did not resolve dependencies'
env['LD_LIBRARY_PATH']=':'.join(loader['torch_library_dirs']+[str(sdk/'lib'),env.get('LD_LIBRARY_PATH','')])
config={'revision':REVISION,'CANN_root':str(home),'setup':str(setup),'SHMEM_ROOT':str(sdk),'SHMEM_sha256':sdk_before,'SHMEM_rebuilt':False,'DeepJIT_revision':'65f513952b8771408a19202f65e36398522db6db','fmt_revision':'40626af88bd7df9a5fb80be7b25ac85b122d6c21','source_bundle_sha256':BUNDLE_SHA,'torch_library_dirs':loader['torch_library_dirs'],'actual_device_JIT':'not invoked in build phase'}
(root/'build-plan.json').write_text(json.dumps(config,indent=2));wheels=root/'wheels';wheels.mkdir()
with (root/'wheel-build.log').open('w') as log:
 p=subprocess.run(prefix+[py,'-m','pip','wheel','--no-deps','--no-build-isolation','--wheel-dir',str(wheels),str(source)],cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
if p.returncode:
 lines=(root/'wheel-build.log').read_text(errors='replace').splitlines();hits=[{'line':i+1,'text':s[:400]} for i,s in enumerate(lines) if re.search(r'fatal error:|CMake Error|RuntimeError:|ImportError:|ModuleNotFoundError:|FAILED:',s)]
 result=dict(config,status='BUILD_FAILED',exit_code=p.returncode,first_error=hits[0] if hits else {'text':'See wheel-build.log'})
else:
 found=list(wheels.glob('*.whl'));assert len(found)==1
 wheel=found[0]
 with zipfile.ZipFile(wheel) as z:
  candidates=[n for n in z.namelist() if n=='deep_ep/_build_info.json'];assert len(candidates)==1
  info=json.loads(z.read(candidates[0]));(root/'wheel-build-info.json').write_text(json.dumps(info,indent=2))
  cann=info.get('cann',info.get('configuration',{}).get('cann',{}));assert str(cann.get('version','')).startswith('9.3'),'Wheel does not record CANN9.3'
  native=[n for n in z.namelist() if n.startswith('deep_ep/') and n.endswith('.so')]
  assert any('/_C.' in n for n in native)
 with (root/'wheel-install.log').open('w') as log:
  p=subprocess.run(prefix+[py,'-m','pip','install','--no-deps','--target',str(runtime/'site'),str(wheel)],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
 assert p.returncode==0,'Isolated wheel install failed; see wheel-install.log'
 native_files=[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (runtime/'site/deep_ep').glob('*.so')]
 result=dict(config,status='WHEEL_AND_ISOLATED_INSTALL_PASS',wheel=str(wheel),wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),runtime=str(runtime),source=str(source),native_libraries=native_files,actual_device_JIT='pending guarded fixed-route invoke')
assert hashlib.sha256(sdk_lib.read_bytes()).hexdigest()==sdk_before,'SDK changed during preparation'
(root/'build-receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def main():
    base = Path.cwd()
    assert base.name == 'b62d45ee-064f-4028-a400-c89df48a7829'
    location = json.loads((base / 'cann93-deepep-series-location.json').read_text())
    archive = Path(location['archive'])
    policy = json.loads((archive / 'authorization-and-policy.json').read_text())
    assert policy['TileXR_enabled'] is False
    assert policy.get('foundation_status') == 'PASS', 'Guarded Torch/NPU foundation must pass before building'
    module = runpy.run_path(str(base / 'productfa10-performance-driver.py'))
    deployments = {r['host']: r['result'] for r in json.loads(
        (archive / 'monitor-deployment.json').read_text())}
    roots = []
    failure = None
    build_attempt = uuid.uuid4().hex[:8]
    for name in ['fresh-build-results.json', 'build-summary.json']:
        previous = archive / name
        if previous.is_file():
            (archive / (previous.stem + '-before-' + build_attempt + '.json')).write_bytes(previous.read_bytes())
    with (archive / 'source-git.log').open('w', encoding='utf-8') as log:
        dependencies = [(name, git_archive(archive / ('dep-' + name.rsplit('/', 1)[1] + '.git'),
                                            url, revision, log))
                        for name, url, revision in DEPS]
        for label, revision in REVISIONS:
            source = git_archive(archive / 'source.git', 'https://github.com/qizhiliu0639/DeepEP.git',
                                 revision, log)
            bundle = archive / (label + '-source-' + build_attempt + '.tar.gz')
            assert not bundle.exists(), 'Do not replay source preparation'
            merge_archive(bundle, [('', source)] + dependencies)
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            root = '/root/deepep-build-validation/' + location['series'] + '-' + label + '-' + build_attempt

            def transfer(host):
                try:
                    create = ('import pathlib,json\np=pathlib.Path(' + repr(root) +
                              ");p.mkdir();(p/'source').mkdir();print(json.dumps({'created':str(p)}))")
                    module['remote'](host, create, 30)
                    with bundle.open('rb') as f:
                        r = subprocess.run(module['PRE'] + ['root@' + host, 'tar', '-xzf', '-',
                                                           '--no-same-owner', '-C', root + '/source'],
                                           stdin=f, capture_output=True, timeout=90)
                    assert r.returncode == 0, 'Source transfer failed'
                    prefix = ('ROOT=' + repr(root) + '\nREVISION=' + repr(revision) +
                              '\nBUNDLE_SHA=' + repr(digest) + '\n')
                    body = prefix + REMOTE_BUILD
                    compile(body, 'fresh-wheel-build-worker', 'exec')
                    code = ('import pathlib,json,hashlib\np=pathlib.Path(' + repr(root) +
                            ")/'build-worker.py';p.write_text(" + repr(body) +
                            ",encoding='utf-8');print(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))")
                    proof = module['remote'](host, code, 30)
                    assert proof['sha256'] == hashlib.sha256(body.encode()).hexdigest()
                    return dict(host=host, prepared=True, root=root)
                except Exception as e:
                    return dict(host=host, prepared=False, result=dict(status='PREPARATION_FAILED',
                                first_error=(type(e).__name__ + ': ' + str(e))[-600:], root=root))

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                prepared = list(pool.map(transfer, module['HOSTS']))
            execution = None
            if all(r['prepared'] for r in prepared):
                nonce = uuid.uuid4().hex
                configs = {host: dict(
                    argv=[deployments[host]['agent_python'], root + '/build-worker.py'],
                    cwd=root, environment={}, nonce=nonce,
                    agent_python=deployments[host]['agent_python'], evidence_root=root + '/guard',
                    launch_ledger=root + '/build-launch-once.json', launcher_timeout=1050,
                    run_interval=2, probe_budget=8, heartbeat_timeout=8, term_grace=3)
                    for host in module['HOSTS']}
                agents = {host: deployments[host]['guard'] for host in module['HOSTS']}
                execution = wait_then_run(module['PRE'], module['HOSTS'], agents, configs,
                                          archive / ('guarded-build-' + label + '-' + build_attempt),
                                          base / 'cann93-deepep-experiment.lock', wait_seconds=900)
                (archive / (label + '-build-guard-execution-' + build_attempt + '.json')).write_text(json.dumps(execution, indent=2))

                def harvest(host):
                    code = ('import pathlib,json\np=pathlib.Path(' + repr(root) +
                            ")/'build-receipt.json';print(p.read_text() if p.is_file() else "
                            "json.dumps({'status':'NO_BUILD_RECEIPT','root':str(p.parent)}))")
                    try:
                        result = module['remote'](host, code, 30)
                    except Exception as e:
                        result = dict(status='HARVEST_FAILED', first_error=str(e)[-400:])
                    if not execution['process_execution_accepted']:
                        result['status'] = 'INTERRUPTED_OR_UNACCEPTED_BUILD'
                        result['first_error'] = execution.get('reason')
                    return dict(host=host, result=result)

                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    hosts = list(pool.map(harvest, module['HOSTS']))
            else:
                hosts = [dict(host=r['host'], result=r.get('result', dict(
                    status='NOT_STARTED_PEER_PREPARATION_FAILED'))) for r in prepared]
            entry = dict(label=label, revision=revision, root=root, hosts=hosts,
                         source_bundle_sha256=digest, guard_execution=execution)
            roots.append(entry)
            (archive / 'fresh-build-results.json').write_text(json.dumps(roots, indent=2))
            if not all(h['result']['status'] == 'WHEEL_AND_ISOLATED_INSTALL_PASS' for h in hosts):
                failure = entry
                break
    summary = dict(status='BUILD_STOPPED_FIRST_ERROR' if failure else 'ALL_FRESH_WHEELS_PASS',
                   series=location['series'], TileXR_enabled=False, device_launch=False,
                   builds=[dict(label=r['label'], revision=r['revision'],
                                hosts=[dict(host=h['host'], status=h['result']['status'],
                                            first_error=h['result'].get('first_error'),
                                            wheel_sha256=h['result'].get('wheel_sha256'))
                                       for h in r['hosts']]) for r in roots], archive=str(archive))
    (archive / 'build-summary.json').write_text(json.dumps(summary, indent=2))
    text = json.dumps(summary)
    assert len(text.encode()) < 2600
    print(text)


if __name__ == '__main__':
    main()
