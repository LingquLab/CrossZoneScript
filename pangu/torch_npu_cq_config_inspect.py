"""只读核对双机安装头文件和 Torch-NPU 配置键，确认 CQ 深度配置入口；不创建通信资源。"""
import argparse
import concurrent.futures
import json

import arcvexa_mc2_16p as host


INSPECT = r'''
import importlib.util,json,pathlib,re
root=pathlib.Path('/usr/local/Ascend/cann-9.2.2')
headers=[]
for relative in ('include/hccl/hccl_types.h','include/hccl/hccl_comm.h','include/hcomm_channel.h','include/hccl/hcomm_channel.h'):
 p=root/relative
 if not p.is_file():continue
 lines=p.read_text(errors='replace').splitlines()
 hits=[{'line':i,'text':line[:400]} for i,line in enumerate(lines,1) if re.search(r'\bsqDepth\b|\bscqDepth\b|ChannelSqDepth|ChannelScqDepth|HCCL_COMM_CONFIG_VERSION|CQ_DEPTH|recvCqDepth|sendCqDepth',line)]
 headers.append({'path':str(p),'matches':hits[:8]})
spec=importlib.util.find_spec('torch_npu')
package=pathlib.Path(spec.origin).parent
libs=[]
for p in (root/'lib64/libhccl.so',root/'lib64/libhcomm.so',package/'lib/libtorch_npu.so'):
 with p.open('rb') as stream:data=stream.read(268435456)
 keys=sorted({s.decode('ascii') for s in re.findall(rb'hccl_[a-z][a-z0-9_]{3,60}',data) if not s.startswith(b'hccl_comm_')})
 cqstrings=[]
 for match in re.finditer(rb'[\x20-\x7e]{5,500}',data):
  line=match.group().decode('ascii')
  if re.search(r'CQ_DEPTH|sqDepth|scqDepth|cqDepth|cq_depth|Effective depth|scq_depth|sq_depth',line):cqstrings.append(line[:400])
 libs.append({'path':str(p),'bytes_scanned':len(data),'torch_config_keys':keys[:80] if p.name=='libtorch_npu.so' else [],'cq_strings':cqstrings[:20]})
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'read_only':True,'headers':headers,'libraries':libs}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', help='Bridge 参数文件，无额外参数')
    args = parser.parse_args()
    if args.args_file:
        from pathlib import Path
        assert json.loads(Path(args.args_file).read_text(encoding='utf-8')) == {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda name: host.remote(name, INSPECT, activate=True, timeout=60), host.HOSTS))
    result = dict(read_only=True, workloads_launched=False, hosts=dict(zip(host.HOSTS, values)))
    assert len(json.dumps(result).encode()) < 60000
    print(json.dumps(result))


if __name__ == '__main__':
    main()
