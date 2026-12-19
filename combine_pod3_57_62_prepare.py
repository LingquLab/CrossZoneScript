"""Deploy/build the historical baseline only on .57; verify both POD3 nodes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import shlex
import shutil
import sys
import tarfile
import tempfile
import combine_deploy_ep16 as deploy
import combine_build_runner as builder
import combine_ep16_correctness as runner
import combine_ep16_perf_preflight as preflight
from combine_pod3_57_62_preflight import HOSTS, REVISION, PORTS

DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+REVISION[:12]
EXPECTED={'combine.o':'440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313',
          'combine_distributed_host':'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0'}

def install_baseline():
    """Explicit historical replay: fetch and verify the immutable tested SHA."""
    git=shutil.which('git')
    ssh=shutil.which('ssh')
    if not git or not ssh or not Path(deploy.KEY).is_file():
        raise RuntimeError('GREEN_TOOLS_OR_KEY_UNAVAILABLE')
    with tempfile.TemporaryDirectory(prefix='pod3-baseline-',dir=Path.cwd()) as temporary:
        root=Path(temporary)
        repository=root/'baseline.git'
        archive=root/'baseline.tar'
        deploy.run('baseline-init',[git,'init','--bare','--quiet',str(repository)],15)
        deploy.run('baseline-origin',[git,'--git-dir',str(repository),'remote','add','origin',deploy.ORIGIN],15)
        deploy.run('baseline-fetch',[git,'--git-dir',str(repository),'fetch','--depth=1','origin',REVISION],150)
        actual=deploy.run('baseline-sha',[git,'--git-dir',str(repository),'rev-parse','FETCH_HEAD'],15).strip()
        if actual!=REVISION:
            raise RuntimeError('IMMUTABLE_BASELINE_SHA_MISMATCH')
        deploy.run('baseline-archive',[git,'--git-dir',str(repository),'archive','--format=tar',
                                      '--output='+str(archive),REVISION],45)
        archive_hash=hashlib.sha256(archive.read_bytes()).hexdigest()
        with tarfile.open(archive,'r:') as contents:
            files={member.name:hashlib.sha256(contents.extractfile(member).read()).hexdigest()
                   for member in contents.getmembers() if member.isfile()}
        if len(files)!=339:
            raise RuntimeError('BASELINE_SOURCE_FILE_COUNT_MISMATCH')
        settings={'commit':REVISION,'branch':deploy.BRANCH,'origin':deploy.ORIGIN,
                  'destination':DESTINATION,'archive_sha256':archive_hash,
                  'manifest_sha256':hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()}
        program=deploy.SNAPSHOT_INSTALL.replace('SETTINGS_JSON_LITERAL',repr(json.dumps(settings)))
        payload=program.encode('utf-8')
        loader='import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
        with tempfile.TemporaryFile() as packet, archive.open('rb') as source:
            packet.write(str(len(payload)).encode('ascii')+b'\n'+payload)
            shutil.copyfileobj(source,packet)
            packet.seek(0)
            output=deploy.remote(ssh,HOSTS[0],'python3 -c '+shlex.quote(loader),110,packet)
        markers=[line for line in output.splitlines() if line.startswith('CZD_DEPLOY ')]
        if len(markers)!=1 or markers[0] not in ['CZD_DEPLOY CREATED','CZD_DEPLOY ALREADY_PRESENT']:
            raise RuntimeError('DEPLOYMENT_RECEIPT_MISSING')
        return {'host':HOSTS[0],'status':markers[0].split()[1], 'source_files':len(files),
                'archive_sha256':archive_hash,'source_commit':REVISION,'destination':DESTINATION}

def emit(result):
    Path('combine-pod3-57-62-prepared.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    ok=result.get('status')=='PASS'
    print(json.dumps(result,sort_keys=True),file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1

def main():
    deploy.HOSTS=HOSTS
    inventory=json.loads(Path('combine-pod3-57-62-inventory.json').read_text(encoding='utf-8'))
    if (inventory['source_commit']!=REVISION or inventory['status']!='PASS'
            or [item['host'] for item in inventory['hosts']]!=list(HOSTS)):
        raise RuntimeError('CURRENT_SESSION_INVENTORY_REQUIRED')
    result={'status':'BLOCKED','source_commit':REVISION,'hosts':list(HOSTS),'npu_launched':False}
    result['deployment']=install_baseline()
    program=('import os, shlex\nos.environ["TILEXR_PREFIX"]="/home/cyj/combine32-compare/install"\n'
             +'host='+repr(HOSTS[0])+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+'\n'+builder.BUILD)
    build=runner.remote_program(HOSTS[0],program,'CZD_BUILD ',510)
    result['build']=build
    if build.get('status')!='PASS':
        result['reason']='BASELINE_BUILD_FAILED'
        return emit(result)
    if not all(build.get(name,{}).get('sha256')==digest for name,digest in EXPECTED.items()):
        result['reason']='BUILT_BINARIES_DIFFER_FROM_HISTORICAL_BASELINE'
        return emit(result)
    program=preflight.PROBE.replace('29823','29853').replace(
        '.combine-ep16-msprof-help.txt','.combine-ep16-msprof-help-79d46ef6.txt')
    def probe(host):
        return runner.remote_program(host,'host='+repr(host)+'\n'+program,'CZD_EP16_PERF_PREFLIGHT ',85)
    with ThreadPoolExecutor(max_workers=2) as pool:
        probes=list(pool.map(probe,HOSTS))
    ready=all(item.get('ready') for item in probes)
    record={'hosts':probes,'ready':ready,'npu_launched':False,'source_commit':REVISION,
            'master_addr':HOSTS[0],'correctness_port':PORTS[0],'profile_port':PORTS[1]}
    Path('combine-ep16-perf-preflight.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    result['preflight']=record
    result['status']='PASS' if ready else 'BLOCKED'
    return emit(result)

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        detail=str(error)[:160] if isinstance(error,(RuntimeError,deploy.StepFailure)) else type(error).__name__
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'reason':detail}),file=sys.stderr)
        sys.exit(1)
