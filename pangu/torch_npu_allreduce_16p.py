"""绿区控制端启动单机或双机 torchrun，检查占用、收集本轮结果并保留日志；节点间不使用 SSH。"""
import argparse
import base64
import concurrent.futures
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import subprocess
import sys
import uuid

import arcvexa_mc2_16p as host


def launch_command(worker, script, output, node_rank, port, mode, audit=None, *, nnodes=2, master_addr=None):
    command = ['timeout', '--signal=TERM', '--kill-after=10', '210', worker,
               '-m', 'torch.distributed.run', '--nnodes=' + str(nnodes), '--nproc-per-node=8',
               '--node-rank=' + str(node_rank), '--master-addr=' + (master_addr or host.ADDRESSES[0]),
               '--master-port=' + str(port), '--max-restarts=0', script, '--output', output,
               '--expected-world-size', str(nnodes * 8)]
    environment = dict(HCCL_SOCKET_IFNAME='ens0f0', HCCL_CONNECT_TIMEOUT='120',
                       HCCL_EXEC_TIMEOUT='45', ASCEND_LAUNCH_BLOCKING='1')
    if mode is not None:
        environment['HCCL_OP_EXPANSION_MODE'] = mode
    setup = 'source ' + shlex.quote(host.CANN + '/set_env.sh') + ' >/dev/null 2>&1 && '
    setup += ' '.join(k + '=' + shlex.quote(v) for k, v in environment.items()) + ' '
    if audit is not None:
        setup += 'LD_AUDIT=' + shlex.quote(audit) + '"${LD_AUDIT:+:${LD_AUDIT}}" '
    setup += shlex.join(command)
    return 'bash -lc ' + shlex.quote(setup)


def accepted(records, nodes, nnodes=2):
    world = nnodes * 8
    expected_sum = world * (world + 1) // 2
    return (len(nodes) == nnodes and all(n.get('exit_code') == 0 for n in nodes) and
            len(records) == world and {r.get('rank') for r in records} == set(range(world)) and
            len({r.get('hostname') for r in records}) == nnodes and
            all(r.get('world_size') == world and r.get('local_rank') == r['rank'] % 8 and
                r.get('status') == 'passed' and r.get('cleanup') == 'completed' and
                len(r.get('checks', [])) == 9 and
                {(c.get('elements'), c.get('iteration')) for c in r['checks']} ==
                {(size, iteration) for size in (1, 1024, 65536) for iteration in range(3)} and
                all(c.get('passed') and c.get('expected') == expected_sum * (c['iteration'] + 1) and
                    c.get('first_value') == c['expected'] for c in r['checks']) for r in records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件，字段对应下列命令行参数')
    parser.add_argument('--hccl-mode', choices=('AIV', 'AI_CPU'), default=None, help='默认沿用 CANN 展开模式')
    parser.add_argument('--master-port', type=int, default=29711, help='torchrun master TCP 端口，默认 29711')
    parser.add_argument('--hosts', nargs='+', choices=host.HOSTS, default=list(host.HOSTS),
                        help='参与主机，各 8 张卡；默认 ma-0 ma-1，单机可指定 --hosts ma-0')
    parser.add_argument('--trace-verbs', action='store_true', help='在本次进程内记录 CQ 参数、errno 和 VmPin；默认关闭，不修改 provider')
    parser.add_argument('--memlock-bytes', type=int, default=None,
                        help='仅为本次进程及子进程设置 memlock，默认不调整；显式范围为大于 64 MiB 至 1 GiB')
    args = parser.parse_args()
    fields = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert isinstance(fields, dict) and not set(fields) - {'hccl_mode', 'master_port', 'trace_verbs', 'memlock_bytes', 'hosts'}
    mode = fields.get('hccl_mode', args.hccl_mode)
    port = fields.get('master_port', args.master_port)
    trace = fields.get('trace_verbs', args.trace_verbs)
    requested = fields.get('memlock_bytes', args.memlock_bytes)
    hosts = fields.get('hosts', args.hosts)
    assert isinstance(hosts, list) and 1 <= len(hosts) <= 2 and len(set(hosts)) == len(hosts) and all(h in host.HOSTS for h in hosts)
    nnodes = len(hosts)
    world = nnodes * 8
    master_addr = '127.0.0.1' if nnodes == 1 else host.ADDRESSES[host.HOSTS.index(hosts[0])]
    assert requested is None or (type(requested) is int and 67108864 < requested <= 1073741824)
    assert type(trace) is bool
    assert mode in (None, 'AIV', 'AI_CPU') and type(port) is int and 1024 <= port <= 65535
    identity = 'torch-npu-allreduce-' + str(world) + 'p-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
    job = host.PC_ROOT / 'run/experiments' / identity
    job.mkdir(parents=True, exist_ok=False)
    host.CAPTURE_DIR = job / 'ssh-captures'
    host.CAPTURE_DIR.mkdir()
    result = dict(job_directory=str(job), status='blocked', launch_attempted=False,
                  node_to_node_ssh=False, control_pc_to_nodes_ssh=True, world_size=world, hosts=hosts,
                  backend='hccl', dtype='float32', elements=[1, 1024, 65536], iterations=3,
                  interface='ens0f0', master_addr=master_addr, master_port=port, hccl_mode=mode or 'CANN default')
    result['trace_verbs'] = trace
    result['trace_method'] = 'glibc_audit' if trace else None
    result['requested_memlock_bytes'] = requested

    def finish():
        (job / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        assert len(json.dumps(result).encode()) < 60000
        print(json.dumps(result))
        if result['status'] != 'passed':
            errors = [dict(rank=r.get('rank'), stage=r.get('stage'), error=r.get('error', '')[:600])
                      for node in result.get('results', {}).values() for r in node.get('records', []) if r.get('error')]
            detail = {k: result.get(k) for k in ('status', 'reason', 'job_directory')}
            detail['rank_errors'] = errors[:2]
            leaders = [r for node in result.get('results', {}).values() for r in node.get('records', [])
                       if r.get('rank') in (0, 8)]
            detail['cq_failures'] = [dict(rank=r['rank'], **call) for r in leaders for call in r.get('verbs_trace', [])
                                     if call.get('event') == 'ibv_create_cq' and not call.get('created')][:2]
            detail['trace_captured_calls'] = sum(r.get('verbs_trace_summary', {}).get('captured_cq_calls', 0) for r in leaders)
            print(json.dumps(detail), file=sys.stderr)
        return 0 if result['status'] == 'passed' else 1

    preflight = host.OCCUPANCY + '''
import resource
e={'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
   'occupancy':occupancy(),'memlock':list(resource.getrlimit(resource.RLIMIT_MEMLOCK))}
try:
 import torch,torch_npu
 e['versions']={'torch':str(torch.__version__),'torch_npu':str(torch_npu.__version__)}
 e['npu_count']=torch.npu.device_count()
except Exception as x:e['import_error']=type(x).__name__+': '+str(x)[:400]
try:
 if PEER is None:e['peer_ping']={'not_required':True,'reason':'single_node'}
 else:
  p=subprocess.run(['ping','-I','ens0f0','-c','2','-W','2',PEER],capture_output=True,text=True,timeout=7)
  e['peer_ping']={'exit_code':p.returncode,'tail':(p.stdout+p.stderr)[-600:]}
except (OSError,subprocess.TimeoutExpired) as x:e['peer_ping']={'error':type(x).__name__}
e['ready']=e['occupancy']['all_idle'] and e.get('npu_count')==8 and not e.get('import_error')
print('ARCVEXA_REMOTE_RESULT '+json.dumps(e))
'''
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        checks = list(pool.map(lambda i: host.remote(hosts[i], 'PEER=' + repr(None if nnodes == 1 else host.ADDRESSES[host.HOSTS.index(hosts[1-i])]) + '\n' + preflight, activate=True), range(nnodes)))
    result['preflight'] = dict(zip(hosts, checks))
    if not all(c.get('ready') for c in checks) or len({c.get('boot_id') for c in checks}) != nnodes:
        result['reason'] = 'preflight_not_ready'
        return finish()
    if requested is not None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            permission = list(pool.map(lambda h: host.check_scoped_memlock(h, requested), hosts))
        result['scoped_memlock_permission'] = dict(zip(hosts, permission))
        if not all(p.get('ready') for p in permission):
            result['reason'] = 'scoped_memlock_change_not_available'
            return finish()
    # ICMP 结果是独立证据；实际 TCP/HCCL 是否可用由本次 torchrun 和 AllReduce 判定。
    root = host.REMOTE_ROOT + '/run/scripts/' + identity
    output = host.REMOTE_ROOT + '/run/experiments/' + identity
    worker, script = root + '/locked_python', root + '/allreduce_rank.py'
    payloads = {'locked_python': host.locked_worker_source(requested).encode(),
                'allreduce_rank.py': Path(__file__).with_name('torch_npu_allreduce_rank.py').read_bytes()}
    if trace:
        payloads['trace_ibv_cq.c'] = Path(__file__).with_name('trace_ibv_cq.c').read_bytes()
    encoded = {name: base64.b64encode(data).decode() for name, data in payloads.items()}
    install = 'import base64,json,pathlib\nr=pathlib.Path(' + repr(root) + ')\nr.mkdir(parents=True,exist_ok=False)\npayloads=' + repr(encoded) + '''
for name,data in payloads.items():
 p=r/name;p.write_bytes(base64.b64decode(data));p.chmod(0o700)
'''
    if trace:
        install += 'import subprocess\no=pathlib.Path(' + repr(output) + ')\no.mkdir(parents=True,exist_ok=False)\n'
        install += '''p=subprocess.run(['cc','-shared','-fPIC','-O2','-Wall','-Wextra','-Werror','-pthread',
 '-DTRACE_DIR="'+str(o)+'"',str(r/'trace_ibv_cq.c'),'-o',str(r/'trace_ibv_cq.so'),'-ldl'],capture_output=True,text=True,timeout=30)
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'ready':p.returncode==0,'compiler_exit':p.returncode,'compiler_error':p.stderr[-1000:]}))
'''
    else:
        install += "print('ARCVEXA_REMOTE_RESULT '+json.dumps({'ready':True}))\n"
    result['setup'] = {h: host.remote(h, install) for h in hosts}
    if not all(v.get('ready') for v in result['setup'].values()):
        result['reason'] = 'setup_failed'
        return finish()

    def launch(index):
        command = launch_command(worker, script, output, index, port, mode, root + '/trace_ibv_cq.so' if trace else None,
                                 nnodes=nnodes, master_addr=master_addr)
        with (job / (hosts[index] + '.log')).open('wb') as log:
            try:
                process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                                          hosts[index], command], stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT, timeout=240)
                return dict(host=hosts[index], exit_code=process.returncode)
            except subprocess.TimeoutExpired:
                return dict(host=hosts[index], error='controller_ssh_timeout')

    result['launch_attempted'] = True
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['nodes'] = list(pool.map(launch, range(nnodes)))
    collect = '''import json,pathlib
r=pathlib.Path(OUTPUT)
records=[json.loads(p.read_text()) for p in sorted(r.glob('allreduce-rank-*.json'))]
for record in records:
 p=r/('verbs-trace-'+str(record['pid'])+'.jsonl')
 if p.is_file():
  with p.open() as stream:trace=[json.loads(line) for _,line in zip(range(64),stream)]
  calls=[c for c in trace if c.get('event')=='ibv_create_cq']
  record['verbs_trace_summary']={'loaded':any(c.get('event')=='trace_loaded' for c in trace),'captured_cq_calls':len(calls),
    'failed_calls':sum(not c['created'] for c in calls),'max_cqe':max((c['cqe'] for c in calls),default=None)}
  if record['rank'] in (0,8):record['verbs_trace']=trace
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'records':records}))
'''
    result['results'] = {h: host.remote(h, 'OUTPUT=' + repr(output) + '\n' + collect) for h in hosts}
    records = [r for v in result['results'].values() for r in v.get('records', [])]
    result['requested_memlock_observed'] = (len(records) == world and all(host.memlock_matches(r.get('memlock'), requested)
                                                                   for r in records)) if requested is not None else None
    result['allreduce_passed'] = accepted(records, result['nodes'], nnodes) and (requested is None or result['requested_memlock_observed'])
    result['all_rank_cleanup_recorded'] = len(records) == world and all(r.get('cleanup') == 'completed' for r in records)
    post = host.OCCUPANCY + '\nprint("ARCVEXA_REMOTE_RESULT "+json.dumps(occupancy()))\n'
    result['occupancy_after'] = {h: host.remote(h, post) for h in hosts}
    result['status'] = 'passed' if result['allreduce_passed'] else 'failed'
    if result['status'] == 'failed':
        result['reason'] = 'allreduce_or_cleanup_failed'
    return finish()


if __name__ == '__main__':
    raise SystemExit(main())
