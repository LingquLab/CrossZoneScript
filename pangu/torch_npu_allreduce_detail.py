"""只读采集指定 AllReduce 实验 leader 的已落盘 plog 和 CANN 配置名称，不启动设备任务。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

import arcvexa_mc2_16p as host


DETAIL = r'''
import json,pathlib,re
logs=[]
for kind in ('debug','run'):
 root=pathlib.Path.home()/'ascend/log'/kind/'plog'
 for p in sorted(root.glob('plog-'+str(PID)+'_*'))[-2:]:
  with p.open('rb') as stream:lines=stream.read(1500000).decode('utf-8','replace').splitlines()
  errors=[{'line':i,'text':s[:600]} for i,s in enumerate(lines,1) if re.search(r'\bERROR\b',s)]
  config=[{'line':i,'text':s[:600]} for i,s in enumerate(lines,1)
    if re.search(r'HCCL_ALGO|algorithm|algoConfig|OP_EXPANSION|opExpansion|QPS_PER_CONNECTION|cqDepth|cqe|cq_depth|wqe|WQE|memlock',s)]
  logs.append({'path':str(p),'bytes':p.stat().st_size,'errors':errors[:12],'config':config[:16]})
keys=set()
for name in ('libhccl.so','libhccl_alg.so','libhccl_plf.so','libhcomm.so'):
 p=pathlib.Path('/usr/local/Ascend/cann-9.2.2/lib64')/name
 with p.open('rb') as stream:raw=stream.read(25000000)
 for k in re.findall(rb'(?:HCCL|HCOMM|HCCP)_[A-Z][A-Z0-9_]{3,100}',raw):
  key=k.decode('ascii')
  if any(word in key for word in ('CQ','WQE','QP','ALGO','SOCKET','TCP','ROCE','RDMA')):keys.add(key)
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'pid':PID,'logs':logs,'installed_config_names':sorted(keys)[:100]}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件，支持 job_directory')
    parser.add_argument('--job-directory', type=Path, help='要读取的 AllReduce 实验目录')
    args = parser.parse_args()
    fields = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert isinstance(fields, dict) and not set(fields) - {'job_directory'}
    selected = fields.get('job_directory', args.job_directory)
    assert selected is not None, 'job_directory required'
    job = Path(selected).resolve()
    assert job.is_relative_to((host.PC_ROOT / 'run/experiments').resolve())
    result = json.loads((job / 'result.json').read_text(encoding='utf-8'))
    leaders = []
    for name, node in result['results'].items():
        assert name in host.HOSTS
        leaders.extend((name, r['pid']) for r in node.get('records', []) if r.get('rank') in (0, 8))
    host.CAPTURE_DIR = job / 'ssh-captures'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda pair: host.remote(pair[0], 'PID=' + str(int(pair[1])) + '\n' + DETAIL), leaders))
    output = dict(read_only=True, workloads_launched=False, job_directory=str(job),
                  hosts={pair[0]: value for pair, value in zip(leaders, values)})
    (job / 'failure-detail.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
    assert len(json.dumps(output).encode()) < 60000
    print(json.dumps(output))


if __name__ == '__main__':
    main()
