"""只读取已结束尝试的节点日志，返回有界的首个错误；不启动测试或清理进程。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re

from pod_transport import PodTransport


REMOTE = r'''
import json,pathlib,re,subprocess
base=pathlib.Path('/tmp/tilexr-dispatch-watch-'+RUN_ID)
def select(path):
 p=pathlib.Path(path)
 if not p.is_file():return {'exists':False}
 text=p.read_text(errors='replace');lines=text.splitlines()
 pattern=r'Traceback|Error:|error:|Exception|FATAL|URMA_CASE_FAIL|Check failed|failed to|Failed to|not found|Aborted|terminate called'
 excerpts=[line[:240] for line in lines if re.search(pattern,line)][:8]
 return {'exists':True,'bytes':p.stat().st_size,'case_begin_count':sum(line.startswith('URMA_CASE_BEGIN ') for line in lines),
         'case_pass_count':sum(line.startswith('URMA_CASE_PASS ') for line in lines),'error_excerpt':excerpts}
root='/workspace/tilexr-dispatch-86d5-'+REVISION[:12]
target=root+'/results/watch/'+RUN_ID+'/'+ATTEMPT+'/batches/qp8_8/rank'+str(NODE*8)+'.log'
# 把同一个纯文件读取函数放进容器，不执行待测程序。
container_source="import pathlib,re,json\n"+SELECT_SOURCE+"\nprint(json.dumps(select("+repr(target)+")))\n"
p=subprocess.run(['docker','exec','-i','deepep_test_zzy','python3','-'],input=container_source,text=True,capture_output=True,timeout=20)
result={'node':NODE,'controller':select(base/(ATTEMPT+'.log')),'container_read_exit':p.returncode}
result['rank_log']=json.loads(p.stdout) if p.returncode==0 else {'exists':None}
print(json.dumps(result))
'''


def main(args):
    for key in ('run_id', 'attempt'):
        assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', args[key])
    assert re.fullmatch('[0-9a-f]{40}', args['revision'])
    # 同一函数定义同时供 Host 和容器使用；只截取函数，不回传源文件。
    select_source = REMOTE.split('def select(path):', 1)[1].split("\nroot=", 1)[0]
    select_source = 'def select(path):' + select_source
    work = Path.cwd() / ('dispatch-attempt-diagnostic-' + args['run_id'])
    transport = PodTransport(args, work)
    def read(node):
        config = dict(RUN_ID=args['run_id'], ATTEMPT=args['attempt'], REVISION=args['revision'],
                      NODE=node, SELECT_SOURCE=select_source)
        source = '\n'.join(k + '=' + repr(v) for k, v in config.items()) + '\n' + REMOTE
        return transport.call(node, source, 40, 'saved-log')
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(read, (0, 6)))
    (work / 'summary.json').write_text(json.dumps(rows, indent=2))
    print(json.dumps({'scope':'saved attempt logs only; no NPU operation','nodes':rows}))
    return 0 if all(row.get('container_read_exit') == 0 for row in rows) else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
