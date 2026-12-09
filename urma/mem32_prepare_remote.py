"""在本任务的独立目录准备单例MEM候选；复用已修复SDK，只构建与CPU核验。"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

BASE = Path('/opt/tilexr-comm-nightly-86d5')
experiment=CONFIG.get('experiment','mem32-canary')
assert experiment in ('mem32-canary','shared-core-canary')
HOME = BASE / experiment
IMPLEMENTATION=CONFIG.get('implementation','mem32-ring8')
REVISION = '589a3af5ca92d774a29097f712854b68c88f1afd'
OLD = BASE / 'suites' / REVISION[:12]
ROOT = HOME / 'suites' / REVISION[:12]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hash(root):
    value = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
            continue
        value.update(path.relative_to(root).as_posix().encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return value.hexdigest()


def main():
    assert not (BASE / 'state/nightly-suite.active.json').exists(), 'BASE_CONTROLLER_ACTIVE'
    assert not (BASE / 'short-watch/active.lock').exists(), 'BASE_WATCHER_ACTIVE'
    assert not (BASE / 'NEEDS_SYNC.json').exists(), 'BASE_DEPLOYMENT_INCOMPLETE'
    assert json.loads((BASE / 'cluster.json').read_text())['deployment_id'] == CONFIG['previous_deployment_id']
    HOME.mkdir(exist_ok=True)
    receipt = HOME / 'prepare.json'
    resume = CONFIG.get('resume_after_line_endings') is True
    if resume:
        previous=json.loads(receipt.read_text())
        assert previous['status']=='FAIL' and previous['npu_test_run'] is False
        assert previous['reason']=='AssertionError:BASE_SOURCE_CHANGED: host/plan.cpp'
        assert len(previous['isolated_nodes'])==8 and all(n.get('status')=='PASS' for n in previous['isolated_nodes'])
        assert not (HOME/'prepare.before-lf-fix.json').exists(),'RESUME_ALREADY_ATTEMPTED'
        (HOME/'prepare.before-lf-fix.json').write_bytes(receipt.read_bytes())
    else:
        assert not receipt.exists(), 'INSPECT_PREVIOUS_PREPARATION_BEFORE_REPLAY'
    report = dict(status='PREPARING', baseline_revision=REVISION, npu_test_run=False,
                  implementation=IMPLEMENTATION, selected_cases=CONFIG['selected_cases'])
    def save():
        receipt.write_text(json.dumps(report, indent=2))
    save()
    try:
        for directory in ('controller', 'state', 'logs', 'incoming'):
            (HOME / directory).mkdir(exist_ok=True)
        for name, text in CONFIG['files'].items():
            assert Path(name).name == name
            (HOME / 'controller' / name).write_text(text)
        sys.path.insert(0, str(HOME / 'controller'))
        import importlib
        overlay_name=CONFIG.get('overlay_module','mem32_overlay')
        assert overlay_name in ('mem32_overlay','shared_core_overlay')
        apply=importlib.import_module(overlay_name).apply
        from pod_transport import PodTransport
        cfg = json.loads((BASE / 'cluster.json').read_text())
        baseline=CONFIG.get('baseline_summary','state/dispatch-nightly-pod94-batch-20261209T085418Z-87258a-d/summary.json')
        assert baseline in ('state/dispatch-nightly-pod94-batch-20261209T085418Z-87258a-d/summary.json','mem32-bulk/state/dispatch-nightly-pod94-mem32-bulk-20261209T111649Z-d73f95/summary.json')
        old_summary=json.loads((BASE/baseline).read_text())
        assert len(CONFIG['selected_cases'])==1
        old_case=old_summary['cases'][CONFIG['selected_cases'][0]]
        assert old_case['status']=='PASS' and old_case.get('metrics'), 'BASELINE_CANARY_MISSING'
        (HOME/'baseline-case.json').write_text(json.dumps(old_case,indent=2))
        report['baseline_case']=dict(name=CONFIG['selected_cases'][0],status='PASS',metrics=old_case['metrics'],
                                     measured_run_id=old_case.get('measured_run_id'))
        assert cfg.get('inventory_file') and cfg.get('identity_file'), 'KEY_ONLY_INVENTORY_REQUIRED'
        transport = PodTransport(cfg, HOME / 'transport')
        def initialise(node):
            source = r'''
import hashlib,json,pathlib,shutil
old=pathlib.Path(OLD);root=pathlib.Path(ROOT)
if RESUME:
 assert root.is_dir() and (root/'install').resolve()==(old/'install').resolve()
 assert not any(p.is_file() for p in (root/'results').rglob('*')),'UNEXPECTED_PREVIOUS_EXECUTION'
 for name,expected in HASHES.items():
  for parent in (old,root):
   data=(parent/'source/tools/urma_coalesce_bench'/name).read_bytes().replace(b'\r\n',b'\n')
   assert hashlib.sha256(data).hexdigest()==expected,'RESUME_SOURCE_CHANGED'
 print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False,reused_isolated_directory=True)))
 raise SystemExit(0)
assert not root.exists(),'CANDIDATE_ALREADY_PRESENT'
root.mkdir(parents=True)
shutil.copytree(old/'source',root/'source',ignore=shutil.ignore_patterns('.git','__pycache__','*.pyc'))
# SDK只读复用，不改变已经验证过的任务副本。
(root/'install').symlink_to(old/'install',target_is_directory=True)
for name in ('env.sh','rootinfo.watch.json','cluster-ready-node.json'):
 text=(old/name).read_text()
 if name=='env.sh':text=text.replace(str(old/'install'),str(root/'install'))
 if name=='cluster-ready-node.json':
  ready=json.loads(text);ready['root']=str(root);text=json.dumps(ready,indent=2)
 (root/name).write_text(text)
(root/'build/urma_sgl').mkdir(parents=True)
(root/'results').mkdir()
print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False)))
'''
            from mem32_overlay import BASE_HASHES
            fields = dict(OLD=str(OLD), ROOT=str(ROOT), NODE=node, RESUME=resume, HASHES=BASE_HASHES)
            return transport.call(node, '\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+source, 120, 'mem32-isolate')
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['isolated_nodes'] = list(pool.map(initialise, range(8)))
        assert all(n.get('status') == 'PASS' for n in report['isolated_nodes']), 'ISOLATION_FAILED'
        bench = ROOT / 'source/tools/urma_coalesce_bench'
        report['overlay_files_sha256'] = apply(bench)
        report['sdk_artifacts'] = [dict(path=str(p.relative_to(ROOT)), sha256=digest(p))
                                   for p in sorted((ROOT/'install').rglob('*.so*')) if p.is_file()]
        cmake = '/usr/bin/cmake'
        script = ('set -e\nsource "$1" >/dev/null 2>&1\n'
                  '"$2" -S "$3" -B "$4" -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL"\n'
                  'exec "$2" --build "$4" --target urma_bench -j 4\n')
        log = HOME / 'logs/build.log'
        with log.open('w') as output:
            process = subprocess.run(['bash','-c',script,'mem32',str(ROOT/'env.sh'),cmake,
                                      str(bench),str(ROOT/'build/urma_sgl')],
                                     stdout=output,stderr=subprocess.STDOUT,timeout=420)
        report['build_exit'] = process.returncode
        if process.returncode:
            report['compiler_errors'] = [line[:250] for line in log.read_text(errors='replace').splitlines()
                                         if 'error:' in line.lower() or 'error ' in line.lower()][:10]
        assert process.returncode == 0, 'MEM32_BUILD_FAILED'
        artifacts = [dict(name=name, sha256=digest(ROOT/'build/urma_sgl'/name),
                          bytes=(ROOT/'build/urma_sgl'/name).stat().st_size)
                     for name in ('urma_bench','urma_coalesce_kernel.o')]
        if CONFIG.get('executable_name')=='python3':
            (ROOT/'build/urma_sgl/python3').hardlink_to(ROOT/'build/urma_sgl/urma_bench')
            artifacts.append(dict(name='python3',sha256=digest(ROOT/'build/urma_sgl/python3'),bytes=(ROOT/'build/urma_sgl/python3').stat().st_size))
        report['artifacts'] = artifacts
        bundle = HOME / 'candidate.tar.gz'
        with tarfile.open(bundle, 'w:gz',dereference=True) as tar:
            for name in report['overlay_files_sha256']:
                tar.add(bench/name,arcname='source/tools/urma_coalesce_bench/'+name)
            for item in artifacts:
                tar.add(ROOT/'build/urma_sgl'/item['name'],arcname='build/urma_sgl/'+item['name'])
        bundle_hash = digest(bundle)
        body = (HOME/'controller/remote_dispatch_control.py').read_text()
        def deploy(node):
            if node:
                transport.copy_to(node,bundle,HOME/'candidate.tar.gz')
            source = r'''
import hashlib,json,pathlib,subprocess,tarfile
root=pathlib.Path(ROOT);home=root.parent.parent
archive=home/'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==BUNDLE_HASH
with tarfile.open(archive) as tar:
 for member in tar.getmembers():
  p=pathlib.PurePosixPath(member.name)
  assert not p.is_absolute() and '..' not in p.parts and member.isfile()
 for member in tar.getmembers():
  p=root/member.name;p.parent.mkdir(parents=True,exist_ok=True)
  p.write_bytes(tar.extractfile(member).read())
  if p.name in ('urma_bench','python3'):p.chmod(0o700)
for item in ARTIFACTS:
 assert hashlib.sha256((root/'build/urma_sgl'/item['name']).read_bytes()).hexdigest()==item['sha256']
for name,expected in OVERLAY.items():
 assert hashlib.sha256((root/'source/tools/urma_coalesce_bench'/name).read_bytes()).hexdigest()==expected
for item in SDK:
 assert hashlib.sha256((root/item['path']).read_bytes()).hexdigest()==item['sha256']
ready=json.loads((root/'cluster-ready-node.json').read_text())
ready.update(root=str(root),artifacts=ARTIFACTS,implementation=IMPLEMENTATION,baseline_revision=REVISION,overlay_files_sha256=OVERLAY)
(root/'cluster-ready-node.json').write_text(json.dumps(ready,indent=2))
p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; ldd "$2"','mem32',str(root/'env.sh'),str(root/'build/urma_sgl/urma_bench')],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and 'not found' not in p.stdout
print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False)))
'''
            fields = dict(ROOT=str(ROOT),NODE=node,BUNDLE_HASH=bundle_hash,ARTIFACTS=artifacts,
                          OVERLAY=report['overlay_files_sha256'],SDK=report['sdk_artifacts'],REVISION=REVISION,IMPLEMENTATION=IMPLEMENTATION)
            row = transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+source,90,'mem32-deploy')
            assert row.get('status') == 'PASS', 'DEPLOY_FAILED'
            check = dict(cfg,root_prefix=str(HOME/'suites')+'/',node=node,revision=REVISION,
                         run_id='mem32-cpu-preflight',action='nightly_prepare',suite='dispatch',
                         seed=cfg['host'],artifacts=artifacts,sdk_artifacts={'dispatch':report['sdk_artifacts']})
            return transport.call(node,'CONFIG='+repr(check)+'\n'+body,120,'mem32-preflight')
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['nodes'] = list(pool.map(deploy,range(8)))
        assert all(n.get('status')=='PASS' and n.get('nightly_cases')==312 for n in report['nodes']), 'CPU_PREFLIGHT_FAILED'
        report['source_tree_sha256'] = tree_hash(ROOT/'source')
        report['controller_tree_sha256'] = tree_hash(HOME/'controller')
        identity = {k:report[k] for k in ('baseline_revision','implementation','source_tree_sha256',
                                         'controller_tree_sha256','overlay_files_sha256','artifacts','sdk_artifacts','selected_cases')}
        identifier = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        cfg.update(root_prefix=str(HOME/'suites')+'/',deployment_id=identifier,
                   sdk_artifacts={'dispatch':report['sdk_artifacts']},
                   implementation=IMPLEMENTATION,baseline_revision=REVISION,
                   overlay_files_sha256=report['overlay_files_sha256'],selected_case_names=CONFIG['selected_cases'],
                   batch_mode=True,batch_size=1,batch_window_seconds=CONFIG.get('window_seconds',270),cooldown_seconds=60,retry_failed=0)
        if CONFIG.get('controller_revision'):cfg['controller_revision']=CONFIG['controller_revision']
        (HOME/'cluster.json').write_text(json.dumps(cfg,indent=2))
        stage = HOME/'state'/('basic-cluster-stage-'+REVISION[:12]);stage.mkdir()
        (stage/'summary.json').write_text(json.dumps(dict(status='PASS',runtime='host',revision=REVISION,
                    deployment_id=identifier,nodes=[dict(node=n,artifacts=artifacts) for n in range(8)]),indent=2))
        (HOME/'MANIFEST.json').write_text(json.dumps(dict(identity,deployment_id=identifier),indent=2))
        report.update(status='CANARY_PREPARED_PAUSED',deployment_id=identifier,
                      mem_workers=32,ub_slots=8,ub_slot_bytes=11264,baseline_untouched=True)
        if experiment=='shared-core-canary':
            report.pop('mem_workers',None)
            report.update(shared_workers=31,dedicated_mem_workers=0,executable_name='python3')
    except Exception as exc:
        report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:200])
    finally:
        save()
    result = {k:v for k,v in report.items() if k not in ('sdk_artifacts','isolated_nodes','nodes')}
    result['nodes'] = [{k:n.get(k) for k in ('node','status','nightly_cases','reason','error_type')}
                       for n in report.get('nodes',[])]
    print(json.dumps(result))
    return 0 if report['status']=='CANARY_PREPARED_PAUSED' else 2


if __name__=='__main__':
    raise SystemExit(main())
