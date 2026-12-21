"""Select an idle POD3 pair, deploy 18067c4, and build I5 on/off plain/D7."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import json
import sys
import uuid
import combine_deploy_ep16 as deploy
from i5_common import REVISION,PREFERRED_HOSTS,SDK_HASH,DESTINATION,MATRIX,PREPARED,prelude,remote_program
from i5_parameters import SOURCE_MANIFEST_SHA256
from probe_constants import READINESS_PROBE,READINESS_EXTRA

BUILD=r'''from pathlib import Path
import hashlib,json,os,shlex,signal,subprocess,sys,traceback
root=Path(destination)
record=json.loads((root/'.combine-deployment.json').read_text())
assert record['commit']==revision,'COMMIT_MISMATCH'
assert hashlib.sha256(json.dumps(record['files'],sort_keys=True).encode()).hexdigest()==source_manifest,'SOURCE_MANIFEST_MISMATCH'
for relative,digest in record['files'].items():
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==digest,'SOURCE_CONTENT_MISMATCH'
assert b'\r\n' not in (root/'tests/megamoe_pooled/run_combine_distributed.sh').read_bytes(),'SOURCE_NOT_LF'
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash,'SDK_MISMATCH'
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
logs=root/'.build/i5-preparation';logs.mkdir(parents=True,exist_ok=False)
report={'host':host,'status':'FAIL','revision':revision,'npu_launched':False,'cann_root':str(cann.resolve()),
    'tilexr_library_sha256':sdk_hash,'source_manifest_sha256':source_manifest,'log_dir':str(logs),'builds':[]}
try:
    for i5,mode,base_port in matrix:
        name=mode+('_i5' if i5 else '');folder=root/'.build/pooled_combine_profile'/name
        command=['set -e','source '+shlex.quote(str(setup)),'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
            'export COMBINE_SEND_WORKERS=8 COMBINE_SLICE_CHANNELS=0 COMBINE_I5='+str(i5)+' PYTHONDONTWRITEBYTECODE=1',
            'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','cd '+shlex.quote(str(root)),
            'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_profile.py','build','--mode',mode])]
        entry={'i5':i5,'mode':mode,'send':8,'reduce':8,'status':'FAIL','log':str(logs/(name+'.log'))}
        with Path(entry['log']).open('wb') as capture:
            process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
            entry['pid']=process.pid;(logs/'active-build.json').write_text(json.dumps(entry,indent=2))
            try:code=process.wait(timeout=700)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:code=process.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5)
                entry['timed_out']=True
        entry['exit_code']=code;report['builds'].append(entry)
        assert code==0,'BUILD_FAILED'
        manifest=json.loads((folder/'build.json').read_text())
        settings={'send_workers':8,'slice_channels':0}
        if i5:settings['i5']=1
        expected={'implementation':'pooled-combine-v8','mode':mode,'settings':settings,
            'hashes':{name:hashlib.sha256((folder/name).read_bytes()).hexdigest() for name in ('combine.o','combine_distributed_host')}}
        assert manifest==expected,'BUILD_MANIFEST_MISMATCH'
        entry.update(status='PASS',build_dir=str(folder),manifest=manifest,binary_bytes={name:(folder/name).stat().st_size for name in manifest['hashes']})
        (logs/'build-summary.json').write_text(json.dumps(report,indent=2))
    report['status']='PASS'
except Exception as error:
    (logs/'failure.log').write_text(traceback.format_exc())
    report['error_category']=type(error).__name__
    if isinstance(error,AssertionError):report['reason']=str(error)[:100]
(logs/'build-summary.json').write_text(json.dumps(report,indent=2))
print('I5_PREPARED '+json.dumps(report,separators=(',',':')))
'''


def probe(host):
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra=READINESS_EXTRA.replace('(29852,29853,29854)','(31200,31300,31403,31503)')
    return remote_program(host,prelude(host=host,checker=checker)+READINESS_PROBE.replace('29819','31200')+'\n'+extra,'CZD_5961_ENVIRONMENT ',115)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    archived=None
    if args.get('resume_environment'):
        previous=json.loads(PREPARED.read_text(encoding='utf-8'))
        assert previous['revision']==REVISION and previous['status']=='BLOCKED','RECOVERY_BINDING'
        assert previous['stage']=='ENVIRONMENT' and previous['npu_launched'] is False,'RECOVERY_EFFECTS_UNKNOWN'
        assert previous['reason']=='FEWER_THAN_TWO_IDLE_READY_HOSTS' and not previous['hosts'] and not previous['nodes'],'RECOVERY_NOT_ENVIRONMENT_ONLY'
        archived=PREPARED.with_name(PREPARED.stem+'-environment-'+uuid.uuid4().hex[:10]+'.json')
        assert not archived.exists(),'RECOVERY_ARCHIVE_EXISTS'
        PREPARED.rename(archived)
    assert not PREPARED.exists(),'PREPARATION_ALREADY_RECORDED_INSPECT_BEFORE_RETRY'
    result={'status':'BLOCKED','revision':REVISION,'candidate_hosts':PREFERRED_HOSTS,'hosts':[],'matrix':MATRIX,
        'destination':DESTINATION,'npu_launched':False,'stage':'ENVIRONMENT','environment':[],'nodes':[]}
    if archived is not None:result['prior_environment_report']=str(archived)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:environments=list(pool.map(probe,PREFERRED_HOSTS))
        result['environment']=environments
        eligible=[row['host'] for row in environments if row.get('environment_ready') and row.get('occupancy')=='idle'
            and row.get('sdk',{}).get('sha256')==SDK_HASH and row.get('cann',{}).get('path')=='/usr/local/Ascend/cann-9.2.0'
            and row.get('free_bytes',0)>1024**3]
        assert len(eligible)>=2,'FEWER_THAN_TWO_IDLE_READY_HOSTS'
        hosts=eligible[:2];result['hosts']=hosts
        result['stage']='DEPLOY';PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
        deploy.HOSTS,deploy.REVISION,deploy.DESTINATION=tuple(hosts),REVISION,DESTINATION
        with Path('i5-18067c4-deploy-output.log').open('w',encoding='utf-8') as capture:
            with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):code=deploy.main()
        assert code==0,'DEPLOYMENT_FAILED'
        result['stage']='BUILD';PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
        def build(host):
            return remote_program(host,prelude(host=host,revision=REVISION,sdk_hash=SDK_HASH,destination=DESTINATION,
                matrix=MATRIX,source_manifest=SOURCE_MANIFEST_SHA256)+BUILD,'I5_PREPARED ',3000)
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(build,hosts))
        result['nodes']=nodes
        assert all(n.get('status')=='PASS' for n in nodes),'REMOTE_BUILD_FAILED'
        assert [b['manifest'] for b in nodes[0]['builds']]==[b['manifest'] for b in nodes[1]['builds']],'CROSS_NODE_BINARY_MISMATCH'
        result.update(status='PASS',stage='COMPLETE')
    except Exception as error:
        result['error_category']=type(error).__name__
        if isinstance(error,(AssertionError,deploy.StepFailure)):result['reason']=str(error)[:160]
    PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact={k:v for k,v in result.items() if k!='environment'}
    compact['environment']=[{k:row[k] for k in ('host','arch','cann','device_models','occupancy','environment_ready','ports_free','free_bytes','status','reason') if k in row} for row in result['environment']]
    output=json.dumps(compact,separators=(',',':'));assert len(output.encode('utf-8'))<30000
    print(output)
    return 0 if result['status']=='PASS' else 1


if __name__=='__main__':
    sys.exit(main())
