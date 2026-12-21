"""Deploy the exact V8 consolidation and build plain mode on the approved pair."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse,contextlib,io,json,sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness
import combine_5961_environment as environment

REVISION='b45a6f449275117e88976319e0145ec86e6a300c'
HOSTS=('7.248.102.61','7.248.102.62')
DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+REVISION[:12]+'-6162-profile-lf'
SDK_HASH='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'
SETTINGS={'send_workers':0,'slice_channels':0}
REPORT=Path('combine-6162-b45a6f4-profile-prepared.json')

BUILD=r'''from pathlib import Path
import hashlib,json,os,shlex,signal,subprocess,sys
root=Path(destination)
assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
assert b'\r\n' not in (root/'tests/megamoe_pooled/run_combine_distributed.sh').read_bytes()
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_profile as profile
assert profile.IMPLEMENTATION=='pooled-combine-v8'
assert profile.ROOT==root/'.build/pooled_combine_profile'
assert profile.MODES['plain']=={'trace':'0','kernel':'pooled_combine_snapshot','iterations':30,'warmup':10}
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
library_hash=hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()
assert library_hash==sdk_hash
logs=root/'.build/profile-preparation';logs.mkdir(parents=True,exist_ok=False)
report={'host':host,'revision':revision,'destination':destination,'mode':'plain','implementation':profile.IMPLEMENTATION,
        'settings':settings,'tilexr_library_sha256':library_hash,'cann_root':str(cann.resolve()),'npu_launched':False,'status':'FAIL'}
command=['set -e','source '+shlex.quote(str(setup)),
         'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
         'export COMBINE_SEND_WORKERS=0 COMBINE_SLICE_CHANNELS=0 PYTHONDONTWRITEBYTECODE=1',
         'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','cd '+shlex.quote(str(root)),
         'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_profile.py','build','--mode','plain'])]
with (logs/'build.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    (logs/'receipt.json').write_text(json.dumps({**report,'build_pid':process.pid},indent=2))
    try:code=process.wait(timeout=900)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try:code=process.wait(timeout=10)
        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5)
        report['timed_out']=True
report['exit_code']=code;folder=profile.directory('plain')
if code==0:
    manifest=json.loads((folder/'build.json').read_text())
    assert manifest=={'implementation':profile.IMPLEMENTATION,'mode':'plain','settings':settings,'hashes':profile.hashes(folder)}
    assert {p.name for p in profile.ROOT.iterdir() if p.is_dir()}=={'plain'}
    report.update(status='PASS',build_dir=str(folder),manifest=manifest,
                  binary_bytes={f:(folder/f).stat().st_size for f in manifest['hashes']})
report['log_dir']=str(logs)
(logs/'build-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_CONSOLIDATED_BUILD '+json.dumps(report,sort_keys=True))
'''

def probe(host):
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra=environment.EXTRA.replace('(29852,29853,29854)','(29930,)')
    program='host='+repr(host)+'\nchecker='+repr(checker)+'\n'+readiness.PROBE.replace('29819','29930')+'\n'+extra
    return runner.remote_program(host,program,'CZD_5961_ENVIRONMENT ',110)

def build_program(host):
    return ('host='+repr(host)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nsettings='+repr(SETTINGS)+'\nsdk_hash='+repr(SDK_HASH)+'\n'+BUILD)

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));assert args['revision']==REVISION
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'destination':DESTINATION,
            'mode':'plain','settings':SETTINGS,'archive_eol':'LF','npu_launched':False,'dependencies_installed':False}
    with ThreadPoolExecutor(max_workers=2) as pool:environments=list(pool.map(probe,HOSTS))
    result['environment']=environments
    ready=all(row.get('environment_ready') and row.get('sdk',{}).get('sha256')==SDK_HASH and
              row.get('cann',{}).get('path')=='/usr/local/Ascend/cann-9.2.0' for row in environments)
    if ready:
        deploy.HOSTS,deploy.REVISION,deploy.DESTINATION=HOSTS,REVISION,DESTINATION
        with contextlib.redirect_stdout(io.StringIO()):
            if deploy.main():raise RuntimeError('SOURCE_DEPLOYMENT_FAILED')
        with ThreadPoolExecutor(max_workers=2) as pool:
            nodes=list(pool.map(lambda host:runner.remote_program(host,build_program(host),'CZD_CONSOLIDATED_BUILD ',1010),HOSTS))
        result['nodes']=nodes
        ok=all(row.get('status')=='PASS' and row.get('tilexr_library_sha256')==SDK_HASH for row in nodes)
        if ok:ok=nodes[0]['manifest']==nodes[1]['manifest']
        result['status']='PASS' if ok else 'FAIL'
    else:result['reason']='ENVIRONMENT_NOT_READY'
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact={k:v for k,v in result.items() if k!='environment'}
    compact['environment']=[{k:row[k] for k in ('host','arch','cann','device_models','occupancy','free_bytes','ports_free') if k in row} for row in environments]
    output=json.dumps(compact,sort_keys=True)
    if result['status']!='PASS' and len(output.encode())>3600:
        output=json.dumps({k:v for k,v in compact.items() if k!='environment'},sort_keys=True)
    assert len(output.encode())<(18000 if result['status']=='PASS' else 3800)
    print(output,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'npu_launched':False}),file=sys.stderr);sys.exit(1)
