#!/usr/bin/env python3
"""只读收集 Sentinel 首次 HCCL 失败调用栈、网络选择环境及本次残留进程数。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect
from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    assert json.loads(parser.parse_args().args_file.read_text()) == {'task': 'pod-sentinel-candidate', 'iteration': 2}
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    inner = r'''import json,os,pathlib,re
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-combine-sentinel/candidate-timer0-bs32-sentinel-candidate-2')
output=root/'megamoe_ep64_timer0_12061628'
reports=[]
for node in range(8):
 p=output/f'node{node:02d}.log'; lines=p.read_text(errors='replace').splitlines()
 failures=[i for i,line in enumerate(lines) if re.search(r'Traceback|RuntimeError:|^ERROR|^\[ERROR\]|ProcessRaisedException|Socket.*[Ff]ail|EI0006',line)]
 first=next((i for i,line in enumerate(lines) if line.strip().startswith('Traceback')),None)
 trace=lines[first:first+38] if first is not None else []
 trace=[line[:650] for line in trace if not re.search(r'password|passwd|secret|token=|authorization|proxy',line,re.I)]
 reports.append({'node':node,'bytes':p.stat().st_size,'trace':trace,'first_errors':[lines[i][:650] for i in failures[:3]]})
keys=('HCCL_SOCKET_IFNAME','HCCL_IF_IP','HCCL_CONNECT_TIMEOUT','HCCL_EXEC_TIMEOUT','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','HCCL_WHITELIST_DISABLE','HCCL_INTRA_PCIE_ENABLE','HCCL_INTRA_ROCE_ENABLE','MASTER_ADDR','MASTER_PORT')
print(json.dumps({'read_only':True,'npu_work_started':False,'nodes':reports,'selected_environment':{k:os.environ[k] for k in keys if k in os.environ},'node07_launch_pidfile':(output/'node07/worker.pid').is_file()}))
'''
    probe = r'''import json,os,pathlib
revision='e1325cea7f450ae6381e616f04ec9d3479153e54'; count=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  if not (p/'comm').read_text().strip().startswith('python'):continue
  cwd=os.readlink(p/'cwd')
  if revision in cwd:count+=1
 except OSError:pass
print(json.dumps({'owned_python_workers':count}))
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        command = 'source /opt/deepgemm-ep64/etc/worker-env.sh && exec ' + shlex.join(['/usr/bin/python3', '-c', inner])
        stdin, out, err = client.exec_command(shlex.join(['timeout', '-k', '3', '35', 'docker', 'exec', 'deepep_test', 'bash', '-lc', command]), timeout=45)
        stdin.close()
        raw, errors = out.read(40001), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 40000
        report = json.loads(raw)
        def one(index):
            peer = clients.get(index)
            own = False
            try:
                if peer is None:
                    peer = connect(index)
                    own = True
                stdin, out, err = peer.exec_command(shlex.join(['python3', '-c', probe]), timeout=15)
                stdin.close()
                raw, errors = out.read(1025), err.read(1025)
                assert out.channel.recv_exit_status() == 0 and not errors
                return {'node': index, **json.loads(raw)}
            except Exception as exc:
                return {'node': index, 'owned_python_workers': None, 'error_type': type(exc).__name__}
            finally:
                if own and peer is not None:
                    peer.close()
        with ThreadPoolExecutor(max_workers=8) as pool:
            report['release'] = list(pool.map(one, range(8)))
        print(json.dumps(report), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__, 'read_only': True, 'npu_work_started': False}))
        raise SystemExit(2)
