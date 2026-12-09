#!/usr/bin/env python3
"""机器端交接入口：运行/状态/停止，以及只使用本地源码的CPU重建和同步。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time

from pod_transport import PodTransport
from nightly_status import read_status


def tree_hash(root):
    root=Path(root);digest=hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if not path.is_file() or '__pycache__' in path.parts or path.suffix=='.pyc':continue
        digest.update(str(path.relative_to(root)).encode()+b'\0'+hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def atomic(path,data):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,indent=2));temp.replace(path)


class Cluster:
    def __init__(self,root):
        self.root=Path(root)
        if (self.root/'NODE.json').is_file():assert json.loads((self.root/'NODE.json').read_text())['node']==0,'RUN_CONTROL_COMMANDS_ON_NODE0'
        self.config=json.loads((self.root/'cluster.json').read_text())
        self.state=self.root/'state'
        self.ready=self.state/('dispatch-nightly-ready-'+self.config['revision'][:12])
        self.transport=PodTransport(self.config,self.root/'transport')

    def native(self,suite):
        revision=self.config['revision'] if suite=='dispatch' else self.config['burst_revision']
        return revision,Path(self.config['root_prefix']+revision[:12])

    def stage(self,suite):
        revision,_=self.native(suite)
        path=self.state/('basic-cluster-stage-'+revision[:12])/'summary.json'
        return path,json.loads(path.read_text())

    def idle_controller(self):
        assert not (self.state/'nightly-suite.active.json').exists(),'RUN_OR_RECOVERY_ACTIVE: stop and confirm cleanup before rebuilding/deploying'

    def rebuild(self,suite):
        self.idle_controller();revision,root=self.native(suite)
        atomic(self.root/'NEEDS_SYNC.json',dict(suite=suite,reason='REBUILD_NOT_YET_DEPLOYED'))
        cmake='/usr/bin/cmake' if Path('/usr/bin/cmake').is_file() else shutil.which('cmake');assert cmake
        script='set -e; source "$1"; "$2" -S "$3" -B "$4" -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL"; exec "$2" --build "$4" --target urma_bench -j 4'
        logs=self.root/'logs';logs.mkdir(exist_ok=True)
        log=logs/(suite+'-rebuild-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'.log')
        with log.open('w') as output:
            code=subprocess.call(['bash','-c',script,'rebuild',str(root/'env.sh'),cmake,str(root/'source/tools/urma_coalesce_bench'),str(root/'build/urma_sgl')],stdout=output,stderr=subprocess.STDOUT)
        assert code==0,'REBUILD_FAILED: '+str(log)
        return dict(status='BUILT_NEEDS_DEPLOY',suite=suite,base_revision=revision,log=str(log),npu_test_run=False)

    def deploy(self,suite):
        self.idle_controller();revision,root=self.native(suite)
        atomic(self.root/'NEEDS_SYNC.json',dict(suite=suite,reason='DEPLOYMENT_IN_PROGRESS'))
        artifacts=[dict(name=name,sha256=hashlib.sha256((root/'build/urma_sgl'/name).read_bytes()).hexdigest(),bytes=(root/'build/urma_sgl'/name).stat().st_size) for name in ('urma_bench','urma_coalesce_kernel.o')]
        source_hash=tree_hash(root/'source');packages=self.root/'packages';packages.mkdir(exist_ok=True)
        bundle_id=hashlib.sha256(json.dumps(dict(source=source_hash,artifacts=artifacts),sort_keys=True).encode()).hexdigest()
        archive=packages/(suite+'-'+bundle_id[:20]+'.tar.gz')
        control_files={p.name:p.read_text() for p in (self.root/'controller').iterdir() if p.is_file() and p.suffix in ('.py','.md','.json','.cmd')}
        with tarfile.open(archive,'w:gz',dereference=True) as bundle:
            for name in ('source','install','env.sh','build/urma_sgl/urma_bench','build/urma_sgl/urma_coalesce_kernel.o'):
                bundle.add(root/name,arcname=name,filter=lambda item:None if '__pycache__' in Path(item.name).parts or item.name.endswith('.pyc') else item)
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        def apply(node):
            destination=self.root/'incoming'/archive.name
            setup='from pathlib import Path;import json\nPath('+repr(str(destination.parent))+').mkdir(parents=True,exist_ok=True)\nprint(json.dumps({"status":"PASS"}))'
            assert self.transport.call(node,setup,30,'mkdir')['status']=='PASS'
            self.transport.copy_to(node,archive,destination)
            code="""import hashlib,json,pathlib,subprocess,tarfile,time
root=pathlib.Path(ROOT);archive=pathlib.Path(ARCHIVE)
assert hashlib.sha256(archive.read_bytes()).hexdigest()==DIGEST
with tarfile.open(archive) as bundle:
 for member in bundle.getmembers():
  name=pathlib.PurePosixPath(member.name)
  assert not name.is_absolute() and '..' not in name.parts and (member.isfile() or member.isdir())
 source=root/'source'
 if source.exists():source.rename(root/('source.previous-'+str(time.time_ns())))
 if hasattr(tarfile,'data_filter'):bundle.extractall(root,filter='data')
 else:bundle.extractall(root)
for item in ARTIFACTS:assert hashlib.sha256((root/'build/urma_sgl'/item['name']).read_bytes()).hexdigest()==item['sha256']
import sys
for name,text in CONTROL_FILES.items():
 assert pathlib.Path(name).name==name
 (pathlib.Path(CONTROL)/name).write_text(text)
sys.path.insert(0,CONTROL)
from cluster_handoff import tree_hash
assert tree_hash(root/'source')==SOURCE_HASH
p=subprocess.run(['bash','-c','source "$1"; ldd "$2"','check',str(root/'env.sh'),str(root/'build/urma_sgl/urma_bench')],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and 'not found' not in p.stdout
path=root/'cluster-ready-node.json';ready=json.loads(path.read_text());ready.update(status='PASS',artifacts=ARTIFACTS,source_tree_sha256=SOURCE_HASH)
path.write_text(json.dumps(ready,indent=2))
print(json.dumps(ready))
"""
            fields=dict(ROOT=str(root),ARCHIVE=str(destination),DIGEST=digest,ARTIFACTS=artifacts,SOURCE_HASH=source_hash,CONTROL=str(self.root/'controller'),CONTROL_FILES=control_files)
            result=self.transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+code,120,'apply-'+suite)
            assert result.get('status')=='PASS','DEPLOY_FAILED_NODE_'+str(node)
            return result
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(apply,range(8)))
        path,stage=self.stage(suite);stage.update(status='PASS',nodes=rows,bundle_sha256=digest,bundle_path=str(archive),source_tree_sha256=source_hash)
        atomic(path,stage)
        self.refresh_deployment()
        (self.root/'NEEDS_SYNC.json').unlink(missing_ok=True)
        return dict(status='DEPLOYED',suite=suite,deployment_id=self.config['deployment_id'],npu_test_run=False)

    def refresh_deployment(self):
        suites={}
        for suite in ('dispatch','burst'):
            revision,root=self.native(suite);_,stage=self.stage(suite)
            sdk=[dict(path=str(p.relative_to(root)),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                 for p in sorted((root/'install').rglob('*.so*')) if p.is_file()]
            suites[suite]=dict(base_revision=revision,source_tree_sha256=tree_hash(root/'source'),artifacts=stage['nodes'][0]['artifacts'],sdk_artifacts=sdk)
        deployment=dict(suites=suites,controller_tree_sha256=tree_hash(self.root/'controller'))
        identifier=hashlib.sha256(json.dumps(deployment,sort_keys=True).encode()).hexdigest()
        deployment.update(deployment_id=identifier,status='PREPARED_PAUSED',expected_cases=320)
        deployment['archives']={suite:self.stage(suite)[1].get('bundle_path',str(self.native(suite)[1]/'cluster-bundle.tar.gz')) for suite in ('dispatch','burst')}
        self.config.update(deployment_id=identifier,sdk_artifacts={suite:meta['sdk_artifacts'] for suite,meta in suites.items()});atomic(self.root/'cluster.json',self.config)
        start=json.loads((self.ready/'start-args.json').read_text());start.update(self.config,start=True);atomic(self.ready/'start-args.json',start)
        ready=json.loads((self.ready/'summary.json').read_text())
        for name in ('nightly_records.py','pod_run_grouped_nightly.py'):
            if (self.root/'controller'/name).is_file():ready['runner_sha256'].setdefault(name,'pending')
        for name in ready['runner_sha256']:
            data=(self.root/'controller'/name).read_bytes();(self.ready/'runner'/name).write_bytes(data)
            ready['runner_sha256'][name]=hashlib.sha256(data).hexdigest()
        ready.update(deployment_id=identifier,artifacts=suites['dispatch']['artifacts']);atomic(self.ready/'summary.json',ready)
        atomic(self.root/'DEPLOYMENT.json',deployment)
        atomic(self.root/'CONTROLLER_SHA256.json',{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.root/'controller').iterdir() if p.is_file()})
        snapshots=self.root/'deployments'/identifier;snapshots.mkdir(parents=True,exist_ok=True)
        atomic(snapshots/'manifest.json',deployment)

    def check(self):
        results=[]
        for suite in ('dispatch','burst'):
            revision,root=self.native(suite);_,stage=self.stage(suite)
            body=(self.root/'controller/remote_dispatch_control.py').read_text()
            def verify(node):
                cfg=dict(self.config,node=node,revision=revision,run_id='handoff-check-'+revision[:12],suite=suite,
                         action='nightly_prepare',seed=self.config['host'],artifacts=stage['nodes'][0]['artifacts'],
                         adapter_sha256=self.config['burst_adapter_sha256'])
                return self.transport.call(node,'CONFIG='+repr(cfg)+'\n'+body,150,'check-'+suite)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(verify,range(8)))
            results.append(dict(suite=suite,nodes=[dict(node=row['node'],status=row.get('status'),cases=row.get('nightly_cases'),reason=row.get('reason')) for row in rows]))
        passed=all(row['status']=='PASS' and row['cases']==(312 if suite['suite']=='dispatch' else 8) for suite in results for row in suite['nodes'])
        report=dict(status='PASS' if passed else 'FAIL',suites=results,npu_test_run=False,expected_cases=320)
        atomic(self.root/'CHECK.json',report);return report

    def run(self,foreground=False,resume=None):
        assert not (self.root/'NEEDS_SYNC.json').exists(),'REBUILD_OR_DEPLOYMENT_INCOMPLETE'
        ready=json.loads((self.ready/'summary.json').read_text());assert ready['status']=='PREPARED_PAUSED'
        command=[sys.executable,str(self.ready/'start-nightly.py'),'--start']
        if resume:command+=['--resume-run-id',resume]
        if foreground:return subprocess.call(command,cwd=self.state)
        active=self.state/'nightly-suite.active.json'
        if active.is_file():
            old=json.loads(active.read_text());assert not Path('/proc',str(old['pid'])).exists(),'ALREADY_RUNNING'
        logs=self.root/'logs';logs.mkdir(exist_ok=True)
        log=logs/('run-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'.log')
        with log.open('ab') as output:
            child=subprocess.Popen(command,cwd=self.state,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
        return dict(status='START_REQUESTED',pid=child.pid,log=str(log),note='Use status.sh for actual progress')

    def stop(self):
        current=self.ready/'current-run.json'
        if not current.is_file():return dict(status='NOT_STARTED')
        run_id=json.loads(current.read_text())['run_id'];assert __import__('re').fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
        work=self.state/('all-nightly-'+run_id);work.mkdir(exist_ok=True);(work/'stop.requested').touch()
        return dict(status='STOP_REQUESTED',run_id=run_id)


def main(argv=None,root=None):
    parser=argparse.ArgumentParser();subs=parser.add_subparsers(dest='action',required=True)
    run=subs.add_parser('run');run.add_argument('--foreground',action='store_true');run.add_argument('--resume-run-id')
    for name in ('status','stop','check'):subs.add_parser(name)
    for name in ('rebuild','deploy'):subs.add_parser(name).add_argument('suite',choices=('dispatch','burst'))
    args=parser.parse_args(argv)
    try:
        cluster=Cluster(root or Path(__file__).resolve().parent.parent)
        if args.action=='status':result=read_status(cluster.ready)
        elif args.action=='run':result=cluster.run(args.foreground,args.resume_run_id)
        elif args.action=='stop':result=cluster.stop()
        elif args.action=='check':result=cluster.check()
        elif args.action=='rebuild':result=cluster.rebuild(args.suite)
        else:result=cluster.deploy(args.suite)
        if isinstance(result,int):return result
        print(json.dumps(result,ensure_ascii=False,indent=2));return 2 if result.get('status')=='FAIL' else 0
    except (AssertionError,OSError,ValueError,KeyError) as exc:
        print(json.dumps(dict(status='BLOCKED',reason=str(exc) or type(exc).__name__),ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
