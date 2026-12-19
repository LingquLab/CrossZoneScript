"""Build the immutable candidate on two approved hosts and run one EP16 case."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import re
import shlex
import shutil
import sys
import tempfile
import uuid
import combine_build_runner as builder
import combine_deploy_ep16 as deploy
import combine_ep16_readiness as readiness
import combine_ep16_wait as occupancy

RUN = r'''from pathlib import Path
import hashlib, json, os, re, shlex, signal, subprocess, sys
root = Path(destination)
logs = Path('/home/cyj') / run_name
logs.mkdir(exist_ok=False)
report = {'host': host, 'node_rank': node, 'commit': revision, 'log_root': str(logs), 'npu_launched': False}
cann = next(p for p in [Path('/usr/local/Ascend/ascend-toolkit/latest'), Path('/usr/local/Ascend/cann')]
            if (p/'bin/bisheng').is_file())
sdk = Path('/home/cyj/combine32-compare/install')
setup = next(p for p in [cann/'set_env.sh', cann.parent/'set_env.sh'] if p.is_file())
command = [sys.executable, str(root/'tests/megamoe_pooled/run_combine_distributed.py'),
           '--nnodes', '2', '--node-rank', str(node), '--master-addr', '7.248.102.61',
           '--master-port', '29819', '--domain', '0', '--tokens', '8', '--topk', '6',
           '--hidden', '5120', '--aivs', '16', '--iterations', '2', '--timeout', '180',
           '--log-dir', str(logs)]
lines = ['set -e', 'source '+shlex.quote(str(setup)),
         'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json',
         'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
         'exec '+shlex.join(command)]
with (logs/'launcher.log').open('wb') as capture:
    process = subprocess.Popen(['bash', '-lc', '\n'.join(lines)], stdin=subprocess.DEVNULL,
                               stdout=capture, stderr=subprocess.STDOUT, start_new_session=True)
    report['npu_launched'] = True
    report['launcher_pid'] = process.pid
    (logs/'receipt.json').write_text(json.dumps(report, indent=2))
    try:
        code = process.wait(timeout=205)
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
        try:
            code = process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            code = process.wait(timeout=5)
            report['cleanup_indeterminate'] = True
        report['outer_timeout'] = True
report['launcher_exit_code'] = code
results = list(logs.glob('node*/result.json'))
passed = []
rounds = []
errors = []
if len(results) == 1:
    result = json.loads(results[0].read_text())
    report['launcher_status'] = result['status']
    report['log_dir'] = str(results[0].parent)
    report['cleanup_errors'] = result.get('cleanup_errors', [])
    if 'reason' in result:
        report['reason'] = result['reason'][:180]
    for rank in range(node*8, node*8+8):
        path = results[0].parent / ('rank_'+str(rank)+'.log')
        if not path.is_file():
            continue
        text = path.read_bytes()[-131072:].decode('utf-8', errors='replace')
        marker = 'POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations=2'
        if sum(line.strip() == marker for line in text.splitlines()) == 1:
            passed.append(rank)
        for epoch in [1, 2]:
            if len(re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch='+str(epoch)+r' blocks=\d+\r?$', text, re.M)) == 1:
                rounds.append([rank, epoch])
        errors.extend(line[:200] for line in text.splitlines() if line.startswith('POOLED_COMBINE_FAIL'))
        if not errors:
            errors.extend(line[:180] for line in text.splitlines()
                          if re.search(r'\b(?:ERROR|Error|failed|errorCode)\b', line))
report['passed_ranks'] = passed
report['round_passes'] = len(rounds)
report['errors'] = errors[:3]
remaining = []
runner = str(root/'.build/pooled_combine/combine_distributed_host').encode()
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts = path.read_bytes().split(b'\0')
        if parts and parts[0] == runner and b'29819' in parts:
            remaining.append(int(path.parent.name))
    except OSError:
        pass
report['own_ranks_remaining'] = remaining
report['status'] = ('PASS' if code == 0 and len(passed) == 8 and len(rounds) == 16
                    and not remaining and not report.get('cleanup_errors') and not report.get('cleanup_indeterminate') else 'FAIL')
(logs/'ep16-node-summary.json').write_text(json.dumps(report, indent=2))
print('CZD_EP16_NODE '+json.dumps(report, sort_keys=True))
'''

def remote_program(host, program, marker, timeout):
    payload = program.encode('utf-8')
    loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(payload)).encode('ascii') + b'\n' + payload)
        packet.seek(0)
        offset = deploy.LOG.stat().st_size if deploy.LOG.is_file() else 0
        try:
            output = deploy.remote(shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), timeout, packet)
        except deploy.StepFailure as error:
            output = deploy.LOG.read_bytes()[offset:].decode('utf-8', errors='replace') if deploy.LOG.is_file() else ''
            records = [json.loads(line[len(marker):]) for line in output.splitlines() if line.startswith(marker)]
            records = [item for item in records if item.get('host') == host]
            return records[-1] if records else {'host': host, 'status': 'BLOCKED', 'reason': str(error)}
    records = [json.loads(line[len(marker):]) for line in output.splitlines() if line.startswith(marker)]
    if len(records) != 1:
        raise RuntimeError('MISSING_REMOTE_RESULT')
    return records[0]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    if not re.fullmatch('[a-f0-9]{40}', revision):
        raise RuntimeError('INVALID_REVISION')
    deploy.REVISION = revision
    deploy.DESTINATION = '/home/cyj/DeepGEMM-Ascend-combine-'+revision[:12]
    result = {'commit': revision, 'world': 16, 'status': 'BLOCKED', 'npu_launched': False,
              'case': {'tokens': 8, 'topk': 6, 'hidden': 5120, 'aivs': 16, 'epochs': 2, 'dtype': 'BF16'}}
    with contextlib.redirect_stdout(io.StringIO()):
        deployed = deploy.main()
    if deployed:
        return emit(result)
    def build(host):
        program = ('import shlex\nrevision='+repr(revision)+'\nhost='+repr(host)
                   +'\ndestination='+repr(deploy.DESTINATION)+'\n'+builder.BUILD)
        return remote_program(host, program, 'CZD_BUILD ', 510)
    with ThreadPoolExecutor(max_workers=2) as pool:
        builds = list(pool.map(build, deploy.HOSTS))
    result['builds'] = [{key: item[key] for key in ['host', 'status', 'stages', 'combine.o', 'combine_distributed_host'] if key in item}
                        for item in builds]
    if not all(item.get('status') == 'PASS' for item in builds):
        return emit(result)
    if not all(builds[0][name]['sha256'] == builds[1][name]['sha256']
               for name in ['combine.o', 'combine_distributed_host']):
        result['reason'] = 'BINARY_HASHES_DIFFER'
        return emit(result)
    with ThreadPoolExecutor(max_workers=2) as pool:
        checks = list(pool.map(occupancy.wait_host, deploy.HOSTS))
    result['prelaunch_idle'] = [item.get('status') for item in checks]
    if not all(item.get('safe_to_use') for item in checks):
        result['reason'] = 'PRELAUNCH_NOT_READY'
        result['occupancy'] = checks
        return emit(result)
    run_name = 'combine-ep16-correctness-'+revision[:12]+'-'+uuid.uuid4().hex[:12]
    def run(item):
        node, host = item
        program = ('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(revision)
                   +'\ndestination='+repr(deploy.DESTINATION)+'\nrun_name='+repr(run_name)+'\n'+RUN)
        return remote_program(host, program, 'CZD_EP16_NODE ', 250)
    result['npu_launched'] = True
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['nodes'] = list(pool.map(run, enumerate(deploy.HOSTS)))
    result['status'] = 'PASS' if all(node.get('status') == 'PASS' for node in result['nodes']) else 'FAIL'
    return emit(result)

def emit(result):
    Path('combine-ep16-correctness-summary.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    output = dict(result)
    if result['status'] != 'PASS':
        output['builds'] = [{key: value for key, value in item.items() if key in ['host', 'status']}
                            for item in result.get('builds', [])]
        output['build_errors'] = [stage for item in result.get('builds', []) for stage in item.get('stages', [])
                                  if stage.get('exit_code') != 0][:2]
    print(json.dumps(output, sort_keys=True), file=sys.stdout if result['status'] == 'PASS' else sys.stderr)
    return 0 if result['status'] == 'PASS' else 1

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        result = {'status': 'BLOCKED', 'category': type(error).__name__}
        if isinstance(error, deploy.StepFailure):
            result['reason'] = str(error)
        print(json.dumps(result), file=sys.stderr)
        sys.exit(1)
