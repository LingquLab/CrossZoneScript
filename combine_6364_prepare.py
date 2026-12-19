"""Deploy the full immutable source snapshot and build on POD3 .63/.64."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import re
import sys
import combine_deploy_ep16 as deploy
import combine_build_runner as builder
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness

HOSTS = ('7.248.102.63', '7.248.102.64')

METADATA = r'''from pathlib import Path
import json, re, shlex, subprocess
root=Path(destination)
source=json.loads((root/'.combine-deployment.json').read_text())
report['source_commit']=source['commit']
report['source_files']=len(source['files'])
info=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
report['device_models']=sorted(set(re.findall(r'\b(?:Ascend\s*)?(?:910|950)[A-Za-z0-9_-]*\b',info.stdout)))
cann=Path(report['cann']['path'])
profiler=cann/'tools/profiler/bin/msprof'
report['msprof']=str(profiler) if profiler.is_file() else None
report['same_sdk_as_6162']=(report['sdk']['sha256']=='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b')
report['environment_ready']=(report['sdk']['headers'] and report['sdk']['library'] and report['cann']['compiler']
                             and report['rootinfo']['valid'] and all(item['query_ok'] and item['health']==['OK'] for item in report['health']))
if profiler.is_file():
    setup=next((p for p in [cann/'set_env.sh',cann.parent/'set_env.sh'] if p.is_file()),None)
    if setup:
        p=subprocess.run(['bash','-lc','source '+shlex.quote(str(setup))+' >/dev/null 2>&1\n'+shlex.join([str(profiler),'--help'])],
                         capture_output=True,text=True,timeout=25)
        text=p.stdout+p.stderr
        directory=root/'.build/pooled_combine'
        directory.mkdir(parents=True,exist_ok=True)
        (directory/'msprof-help.txt').write_text(text)
        report['profiler_options']={name:name in text for name in ['--task-time','--ai-core','--aic-metrics','--export','--application']}
        report['pipeline_metric_help']=[line.strip()[:240] for line in text.splitlines() if 'PipeUtilization' in line][:2]
print('CZD_6364_METADATA '+json.dumps(report,sort_keys=True))
'''

def emit(result):
    Path('combine-6364-prepared.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    output=json.loads(json.dumps(result))
    for item in output.get('metadata',[]):
        if 'health' in item:
            item['healthy_devices']=sum(x['query_ok'] and x['health']==['OK'] for x in item.pop('health'))
    if result['status']!='PASS':
        output['builds']=[{key:value for key,value in item.items() if key in ['host','status','stages','reason']}
                          for item in output.get('builds',[])]
    print(json.dumps(output,sort_keys=True),file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision']
    assert re.fullmatch('[0-9a-f]{40}',revision)
    deploy.HOSTS=HOSTS
    deploy.REVISION=revision
    deploy.DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+revision[:12]
    result={'status':'BLOCKED','revision':revision,'destination':deploy.DESTINATION,'hosts':list(HOSTS),'npu_launched':False}
    with contextlib.redirect_stdout(io.StringIO()):
        deployed=deploy.main()
    if deployed:
        result['reason']='SOURCE_DEPLOYMENT_FAILED'
        return emit(result)
    def metadata(host):
        checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
        program=('host='+repr(host)+'\nchecker='+repr(checker)+'\ndestination='+repr(deploy.DESTINATION)
                 +'\n'+readiness.PROBE+'\n'+METADATA)
        return runner.remote_program(host,program,'CZD_6364_METADATA ',100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['metadata']=list(pool.map(metadata,HOSTS))
    if not all(item.get('environment_ready') and item.get('msprof') for item in result['metadata']):
        result['reason']='TARGET_ENVIRONMENT_NOT_READY'
        return emit(result)
    def build(host):
        program=('import shlex\nrevision='+repr(revision)+'\nhost='+repr(host)
                 +'\ndestination='+repr(deploy.DESTINATION)+'\n'+builder.BUILD)
        return runner.remote_program(host,program,'CZD_BUILD ',510)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['builds']=list(pool.map(build,HOSTS))
    if not all(item.get('status')=='PASS' for item in result['builds']):
        result['reason']='TARGET_BUILD_FAILED'
        return emit(result)
    if not all(result['builds'][0][name]['sha256']==result['builds'][1][name]['sha256']
               for name in ['combine.o','combine_distributed_host']):
        result['reason']='BINARY_HASHES_DIFFER'
        return emit(result)
    if result['metadata'][0]['sdk']['sha256']!=result['metadata'][1]['sdk']['sha256']:
        result['reason']='SDK_HASHES_DIFFER'
        return emit(result)
    result['status']='PASS'
    return emit(result)

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        output={'status':'BLOCKED','category':type(error).__name__}
        if isinstance(error,deploy.StepFailure):
            output['reason']=str(error)
        print(json.dumps(output),file=sys.stderr)
        sys.exit(1)
