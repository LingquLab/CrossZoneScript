"""只读保存的夜间准备记录与首个失败编译日志；不重放构建或启动NPU。"""
import argparse
import json
from pathlib import Path
import re

from pod_transport import PodTransport


def main(args):
    revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
    root=Path.cwd();report={'scope':'saved build and prepare evidence only; no command replay or NPU operation','revision':revision}
    saved={}
    for label,prefix in [('nightly','dispatch-nightly-ready-'),('build','tilexr-basic-prepare-'),('stage','basic-cluster-stage-')]:
        path=root/(prefix+revision[:12])/'summary.json'
        if not path.is_file():report[label]={'present':False};continue
        data=json.loads(path.read_text());saved[label]=data
        row={key:data.get(key) for key in ('status','active_stage','failure_stage','error_type','reason','npu_test_run')}
        row['nodes']=[{key:n.get(key) for key in ('node','host','status','reason','error_type','nightly_cases','local_cases')} for n in data.get('nodes',[])]
        remote=data.get('remote',{});result=remote.get('result',remote)
        row['remote']={key:result.get(key) for key in ('status','active_stage','failure_stage','error_type','steps','artifacts','npu_test_run','container_exit','error')}
        report[label]=row
    from burst_matrix import REVISION as burst_revision
    for label,prefix in [('burst','burst-nightly-ready-'),('burst_build','tilexr-basic-prepare-'),('burst_stage','basic-cluster-stage-')]:
        path=root/(prefix+burst_revision[:12])/'summary.json'
        if not path.is_file():report[label]={'present':False};continue
        data=json.loads(path.read_text());saved[label]=data
        report[label]={key:data.get(key) for key in ('status','active_stage','failure_stage','error_type','reason','npu_test_run')}
        report[label]['nodes']=[{key:n.get(key) for key in ('node','status','reason','error_type')} for n in data.get('nodes',[])]
        remote=data.get('remote',{});result=remote.get('result',remote)
        report[label]['remote']={key:result.get(key) for key in ('status','active_stage','failure_stage','error_type','steps','container_exit')}
    failed_revision=revision if saved.get('build',{}).get('status')=='FAIL' else burst_revision if saved.get('burst_build',{}).get('status')=='FAIL' else None
    if failed_revision:

        work=root/('nightly-build-diagnostic-'+revision[:12]);transport=PodTransport(args,work)
        source="""import json,pathlib,subprocess
code="import json,pathlib,re\\nroot=pathlib.Path("+repr(ROOT)+")\\nr={}\\nfor name in ('bench_build','bench_configure','sdk_build'):\\n p=root/'logs'/(name+'.log')\\n if p.is_file():\\n  lines=p.read_text(errors='replace').splitlines()\\n  found=[s[:240] for s in lines if re.search(r'error:|fatal error:|Error:|FAILED|undefined reference|AssertionError',s)]\\n  r[name]={'bytes':p.stat().st_size,'error_excerpt':found[:8]}\\nprint(json.dumps(r))\\n"
p=subprocess.run([__import__('sys').executable,'-'] if RUNTIME=='host' else ['docker','exec','-i','deepep_test_zzy','python3','-'],input=code,capture_output=True,text=True,timeout=20)
r={'node':0,'saved_log_read_exit':p.returncode}
if p.returncode==0:r['logs']=json.loads(p.stdout)
else:r['container_unavailable']='is not running' in p.stderr
print(json.dumps(r))
"""
        report['saved_build_logs']=transport.call(0,'RUNTIME='+repr(args.get('runtime','container'))+'\nROOT='+repr(('/tmp/tilexr-native-86d5-' if args.get('runtime')=='host' else '/workspace/tilexr-dispatch-86d5-')+failed_revision[:12])+'\n'+source,40,'saved-build-log')
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
