"""Prepare only V4/V8/V9/V7 plain variants using the candidate's unified build command."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness
import combine_5961_environment as environment

REVISION='378ec1bc55bc253fca10970147e1fc6cdd053d17'
HOSTS=('7.248.102.57','7.248.102.58')
DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+REVISION[:12]+'-5758-f1-combinations-lf'
REPORT=Path('combine-5758-f1-combinations-variants-prepared.json')
VARIANTS={'v4': [1, 0, 32], 'v8': [1, 0, 32], 'v9': [1, 0, 32], 'v7': [1, 0, 32]}
OPTIMIZATIONS={'v4': [1, 0, 0], 'v8': [1, 1, 0], 'v9': [1, 0, 1], 'v7': [1, 1, 1]}
SDK_HASH='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'

BUILD=r'''from pathlib import Path
import hashlib,json,os,shlex,signal,subprocess
root=Path(destination)
assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
assert b'\r\n' not in (root/'tests/megamoe_pooled/run_combine_distributed.sh').read_bytes()
import sys
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_variants as variants
assert list(expected)==['v4','v8','v9','v7']
assert {name:list(variants.VARIANTS[name]) for name in expected}==expected
assert {name:list(variants.OPTIMIZATIONS[name]) for name in expected}==optimizations
assert variants.ROOT==root/'.build/pooled_combine/variants'
cann=Path('/usr/local/Ascend/cann-9.2.0')
sdk=Path('/home/cyj/combine32-compare/install')
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
library_hash=hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()
assert library_hash==sdk_hash
logs=root/'.build/variant-preparation'
logs.mkdir(parents=True,exist_ok=True)
report={'host':host,'revision':revision,'destination':destination,'npu_launched':False,
        'tilexr_library_sha256':library_hash,'cann_root':str(cann.resolve()),'builds':{}}
command=['set -e','source '+shlex.quote(str(setup)),
         'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
         'export PYTHONDONTWRITEBYTECODE=1',
         'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json',
         'cd '+shlex.quote(str(root)),
         'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_variants.py','build','--variants',*list(expected)])]
with (logs/'build.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    (logs/'receipt.json').write_text(json.dumps({**report,'build_pid':process.pid},indent=2))
    try:code=process.wait(timeout=1000)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try:code=process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5)
        report['timed_out']=True
report['exit_code']=code
for name,flags in expected.items():
    folder=variants.directory(name,False)
    if not (folder/'variant.json').is_file():continue
    manifest=json.loads((folder/'variant.json').read_text())
    assert manifest=={'variant':name,'flags':flags,'optimizations':optimizations[name],'light':False,'hashes':variants.hashes(folder)}
    report['builds'][name]={**manifest,'build_dir':str(folder),
        'bytes':{file:(folder/file).stat().st_size for file in manifest['hashes']}}
assert {p.name for p in variants.ROOT.iterdir() if p.is_dir()}==set(expected), 'UNEXPECTED_VARIANT_BUILT'
report['status']='PASS' if code==0 and set(report['builds'])==set(expected) else 'FAIL'
report['log_dir']=str(logs)
(logs/'build-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_VARIANTS_BUILD '+json.dumps(report,sort_keys=True))
'''


def probe(host):
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra=environment.EXTRA.replace('(29852,29853,29854)','(29934,29938,29939,29937)')
    program='host='+repr(host)+'\nchecker='+repr(checker)+'\n'+readiness.PROBE.replace('29819','29930')+'\n'+extra
    return runner.remote_program(host,program,'CZD_5961_ENVIRONMENT ',110)


def build_program(host):
    return ('host='+repr(host)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nexpected='+repr(VARIANTS)+'\noptimizations='+repr(OPTIMIZATIONS)+'\nsdk_hash='+repr(SDK_HASH)+'\n'+BUILD)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'destination':DESTINATION,
            'archive_eol':'LF','variants':VARIANTS,'optimizations':OPTIMIZATIONS,'npu_launched':False,'dependencies_installed':False}
    with ThreadPoolExecutor(max_workers=2) as pool:environments=list(pool.map(probe,HOSTS))
    result['environment']=environments
    ready=all(row.get('environment_ready') and row.get('sdk',{}).get('sha256')==SDK_HASH
              and row.get('cann',{}).get('path')=='/usr/local/Ascend/cann-9.2.0' for row in environments)
    if ready:
        deploy.HOSTS,deploy.REVISION,deploy.DESTINATION=HOSTS,REVISION,DESTINATION
        with contextlib.redirect_stdout(io.StringIO()):
            if deploy.main():raise RuntimeError('SOURCE_DEPLOYMENT_FAILED')
        def build(host):return runner.remote_program(host,build_program(host),'CZD_VARIANTS_BUILD ',1070)
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(build,HOSTS))
        result['nodes']=nodes
        ok=all(n.get('status')=='PASS' and n.get('tilexr_library_sha256')==SDK_HASH for n in nodes)
        if ok:ok=all(nodes[0]['builds'][name]['hashes']==nodes[1]['builds'][name]['hashes'] for name in VARIANTS)
        result['status']='PASS' if ok else 'FAIL'
    else:result['reason']='PREVIOUS_ENVIRONMENT_NOT_READY'
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact={k:v for k,v in result.items() if k!='environment'}
    compact['environment']=[{k:row[k] for k in ('host','arch','cann','device_models','occupancy','free_bytes','ports_free') if k in row} for row in environments]
    text=json.dumps(compact,sort_keys=True)
    if result['status']!='PASS' and len(text.encode())>3200:
        text=json.dumps({k:v for k,v in compact.items() if k!='environment'},sort_keys=True)
    assert len(text.encode())<(20000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'npu_launched':False,
                          'reason':str(error) if isinstance(error,deploy.StepFailure) else ''}),file=sys.stderr)
        sys.exit(1)
