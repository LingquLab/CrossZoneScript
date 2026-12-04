#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""读取 3、6 号主机 READ 留存结果、设备占用和 SIMT launch 的版本匹配声明。"""
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect


REMOTE_CHECK = r'''
import json,pathlib,re,subprocess
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=10)
idle=p.returncode==0 and not p.stderr and 'No process in device.' in p.stdout and 'Process id' not in p.stdout
processes=[]
for f in pathlib.Path('/proc').glob('[0-9]*/comm'):
    try:
        name=f.read_text().strip()
        if name.startswith(('tilexr_urma','all_reduce_test','hydra_pmi','mpiexec')):
            processes.append({'pid':int(f.parent.name),'name':name})
    except (OSError,ValueError):
        pass
root=pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest')
headers=[]
for relative in ('include/acl/acl_rt.h','include/acl/acl_base.h','include/runtime/rt.h','include/runtime/kernel.h','include/runtime/base.h'):
    f=root/relative
    if not f.is_file():
        continue
    lines=f.read_text(errors='replace').splitlines()
    for i,line in enumerate(lines):
        if re.search(r'localMemorySize|ACL_DEV_ATTR_UBUF_PER_VECTOR_CORE',line):
            headers.append({'header':relative,'line':i+1,'excerpt':lines[max(0,i-2):i+3]})
versions=[]
for f in (root/'version.cfg',root/'version.info',root/'aarch64-linux/ascend_toolkit_install.info'):
    if f.is_file():
        versions.extend(line[:180] for line in f.read_text(errors='replace').splitlines() if re.match(r'(version|version_dir|runtime_version)\s*=',line,re.I))
print(json.dumps({'device':0,'idle':idle,'test_processes':processes[:24],'versions':versions[:8],'header_evidence':headers[:12]}))
raise SystemExit(0 if idle and not processes and headers else 2)
'''


def main():
    logging.disable(logging.CRITICAL)
    (Path.cwd() / 'urma-bench').mkdir(exist_ok=True)
    prior = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(prior / 'urma-bench' / 'ssh-deps'))
    previous = Path.cwd().parent / '5735f1d7-9d92-472d-8f2f-cc5af04b5643'
    # 只读取已知名称的结果；缺失时明确报告，不推断此前测试通过。
    for name in ('pair36-read-result.json', 'pair36-read-failure.json'):
        record = previous / 'urma-bench' / '0f6015e4e5d41d819d054d80a073d102b1f49b83' / name
        data = None
        if record.is_file():
            assert record.stat().st_size < 16384
            saved = json.loads(record.read_text(encoding='utf-8'))
            data = {key: saved[key] for key in ('status','stage','revision','host_indices','status_codes','payload_guard_validated','data_and_guard','wqes','doorbells','cqes') if key in saved}
        print(json.dumps({'prior_record':name,'record':data}))
    success = True
    for index in (3, 6):
        client = None
        try:
            client = connect(index)
            stdin, out, err = client.exec_command(shlex.join(['timeout','-k','3','40','python3','-c',REMOTE_CHECK]), timeout=50)
            stdin.close()
            raw, errors = out.read(24000), err.read(4096)
            code = out.channel.recv_exit_status()
            assert not errors and len(raw) < 24000
            print(json.dumps({'host_index':index,'preflight':json.loads(raw),'exit_code':code}))
            success = success and code == 0
        except Exception as exc:
            success = False
            print(json.dumps({'host_index':index,'error_type':type(exc).__name__}))
        finally:
            if client is not None:
                client.close()
    return 0 if success else 2


if __name__ == '__main__':
    raise SystemExit(main())
