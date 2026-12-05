#!/usr/bin/env python3
"""只读查询 paced 任务回执、留存结果和 rank 0 的用例进度。"""
import argparse
import json
import logging
from pathlib import Path
import re
import sys
from pod_common import connect


def read(path):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError): return {}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=read(parser.parse_args().args_file);revision=options['revision'];iteration=options['iteration']
    assert re.fullmatch(r'[0-9a-f]{40}',revision) and isinstance(iteration,int) and iteration>0
    base=Path.cwd();root=base/'urma-bench'/revision/'pod-paced-run'
    state=read(base/'runs/pod-tilexr-paced-run'/str(iteration)/'execution/execution.json')
    state=state.get('execution',state)
    report={'task':f'pod-tilexr-paced-run/{iteration}',
            'execution':{k:state.get(k) for k in ('status','exit_code')},
            'deployed':read(root/'deploy.json'),'launched':(root/'launch.json').exists(),
            'failure':read(root/'failure.json'),'node_exit_codes':read(root/'node-exits.json'),
            'summary':read(root/'verified-summary.json')}
    if report['launched'] and not report['summary']:
        logging.disable(logging.CRITICAL)
        previous=base.parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
        sys.path.insert(0,str(previous/'urma-bench/ssh-deps'))
        client=None
        try:
            client=connect(0)
            remote='/tmp/mega-moe-ceab9981-paced-run-'+revision[:8]+'/results/rank0.log'
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(20)
                size=sftp.stat(remote).st_size
                assert size<=8*1024*1024,'LOG_TOO_LARGE'
                with sftp.open(remote,'rb') as stream: raw=stream.read()
            (root/'watch-rank0.log').write_bytes(raw)
            text=raw.decode('utf-8',errors='replace')
            begun=re.findall(r'^URMA_CASE_BEGIN (\S+)',text,re.M)
            passed=re.findall(r'^URMA_CASE_PASS key=(\S+) rank=0\b',text,re.M)
            report['rank0_progress']={'begun':len(begun),'passed':len(passed),
                                      'latest_case':begun[-1] if begun else None,
                                      'final_pass_marker':'PASS_BATCH rank=0' in text}
            report['rank0_errors']=[line[:450] for line in text.splitlines() if re.search(r'^FAIL|ERROR|error code|timeout',line,re.I)][:4]
        except Exception as error:
            report['progress_query_error']=type(error).__name__
        finally:
            if client:client.close()
    print(json.dumps(report,allow_nan=False),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
