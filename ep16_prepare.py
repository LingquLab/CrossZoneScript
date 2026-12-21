"""Deploy e562653 and build the seven requested configurations, without NPU launch."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import json
import sys
import combine_deploy_ep16 as deploy
from ep16_common import REVISION, HOSTS, SDK_HASH, DESTINATIONS, MATRIX, PREPARED, prelude, remote_program
from probe_constants import READINESS_PROBE, READINESS_EXTRA, SOURCE_MANIFEST_SHA256

BUILD = r'''from pathlib import Path
import hashlib,json,os,shlex,shutil,signal,subprocess,sys,traceback
root=Path(destinations[8])
record=json.loads((root/'.combine-deployment.json').read_text())
assert record['commit']==revision,'COMMIT_MISMATCH'
assert hashlib.sha256(json.dumps(record['files'],sort_keys=True).encode()).hexdigest()==source_manifest,'SOURCE_MANIFEST_MISMATCH'
for relative,digest in record['files'].items():
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==digest,'SOURCE_CONTENT_MISMATCH'
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash,'SDK_MISMATCH'
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
logs=root/'.build/session-preparation';logs.mkdir(parents=True,exist_ok=False)
report={'host':host,'status':'FAIL','revision':revision,'npu_launched':False,'cann_root':str(cann.resolve()),
        'tilexr_library_sha256':sdk_hash,'source_manifest_sha256':source_manifest,'log_dir':str(logs),'builds':[]}
try:
    for send,destination in destinations.items():
        target=Path(destination)
        if target!=root:
            assert not target.exists(),'DESTINATION_ALREADY_EXISTS'
            shutil.copytree(root,target,ignore=shutil.ignore_patterns('.build','__pycache__'))
            copied=json.loads((target/'.combine-deployment.json').read_text());copied['destination']=str(target)
            (target/'.combine-deployment.json').write_text(json.dumps(copied,sort_keys=True,indent=2))
        assert b'\r\n' not in (target/'tests/megamoe_pooled/run_combine_distributed.sh').read_bytes(),'SOURCE_NOT_LF'
    for send,mode in matrix:
        target=Path(destinations[send]);folder=target/'.build/pooled_combine_profile'/mode
        command=['set -e','source '+shlex.quote(str(setup)),
            'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
            'export COMBINE_SEND_WORKERS='+str(send)+' COMBINE_SLICE_CHANNELS=0 PYTHONDONTWRITEBYTECODE=1',
            'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','cd '+shlex.quote(str(target)),
            'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_profile.py','build','--mode',mode])]
        entry={'send':send,'reduce':16-send,'mode':mode,'destination':str(target),'status':'FAIL','log':str(logs/('s'+str(send)+'-'+mode+'.log'))}
        with Path(entry['log']).open('wb') as capture:
            process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
            entry['pid']=process.pid
            (logs/'active-build.json').write_text(json.dumps(entry,indent=2))
            try:code=process.wait(timeout=700)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:code=process.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5)
                entry['timed_out']=True
        entry['exit_code']=code
        report['builds'].append(entry)
        assert code==0,'BUILD_FAILED'
        manifest=json.loads((folder/'build.json').read_text())
        expected={'implementation':'pooled-combine-v8','mode':mode,'settings':{'send_workers':send,'slice_channels':0},
            'hashes':{name:hashlib.sha256((folder/name).read_bytes()).hexdigest() for name in ('combine.o','combine_distributed_host')}}
        assert manifest==expected,'BUILD_MANIFEST_MISMATCH'
        entry.update(status='PASS',manifest=manifest,binary_bytes={name:(folder/name).stat().st_size for name in manifest['hashes']})
        (logs/'build-summary.json').write_text(json.dumps(report,indent=2))
    report['status']='PASS'
except Exception as error:
    (logs/'failure.log').write_text(traceback.format_exc())
    report['error_category']=type(error).__name__
    if isinstance(error,AssertionError):report['reason']=str(error)[:100]
(logs/'build-summary.json').write_text(json.dumps(report,indent=2))
print('EP16_PREPARED '+json.dumps(report,separators=(',',':')))
'''


def probe(host):
    checker = Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra = READINESS_EXTRA.replace('(29852,29853,29854)', '(29930,29933,29934)')
    return remote_program(host, prelude(host=host, checker=checker) + READINESS_PROBE.replace('29819', '29930') + '\n' + extra,
                          'CZD_5961_ENVIRONMENT ', 115)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision'] == REVISION
    assert not PREPARED.exists(), 'PREPARATION_ALREADY_RECORDED_INSPECT_BEFORE_RETRY'
    result = {'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'matrix':MATRIX,'destinations':DESTINATIONS,
              'npu_launched':False,'environment':[],'nodes':[],'stage':'ENVIRONMENT'}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            environments = list(pool.map(probe, HOSTS))
        result['environment'] = environments
        assert all(row.get('environment_ready') and row.get('sdk',{}).get('sha256') == SDK_HASH and
                   row.get('cann',{}).get('path') == '/usr/local/Ascend/cann-9.2.0' for row in environments), 'ENVIRONMENT_NOT_READY'
        result['stage'] = 'DEPLOY'
        PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
        deploy.HOSTS, deploy.REVISION, deploy.DESTINATION = HOSTS, REVISION, DESTINATIONS[8]
        with Path('ep16-deploy-output.log').open('w',encoding='utf-8') as capture:
            with contextlib.redirect_stdout(capture), contextlib.redirect_stderr(capture):
                code = deploy.main()
        assert code == 0, 'DEPLOYMENT_FAILED'
        result['stage'] = 'BUILD'
        PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
        def build(host):
            return remote_program(host,prelude(host=host,revision=REVISION,sdk_hash=SDK_HASH,destinations=DESTINATIONS,
                matrix=MATRIX,source_manifest=SOURCE_MANIFEST_SHA256)+BUILD,'EP16_PREPARED ',5150)
        with ThreadPoolExecutor(max_workers=2) as pool:
            nodes = list(pool.map(build,HOSTS))
        result['nodes'] = nodes
        assert all(n.get('status') == 'PASS' for n in nodes), 'REMOTE_BUILD_FAILED'
        assert [b['manifest'] for b in nodes[0]['builds']] == [b['manifest'] for b in nodes[1]['builds']], 'CROSS_NODE_BINARY_MISMATCH'
        result.update(status='PASS',stage='COMPLETE')
    except Exception as error:
        result.update(error_category=type(error).__name__)
        if isinstance(error,AssertionError):result['reason']=str(error)[:100]
        elif isinstance(error,deploy.StepFailure):result['reason']=str(error)[:160]
    PREPARED.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact={k:v for k,v in result.items() if k!='environment'}
    compact['environment']=[{k:row[k] for k in ('host','arch','cann','device_models','occupancy','environment_ready','ports_free','free_bytes') if k in row} for row in result['environment']]
    output=json.dumps(compact,separators=(',',':'))
    assert len(output.encode('utf-8')) < 30000
    print(output)
    return 0 if result['status']=='PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
