"""执行一个本节点测试，保存日志并返回限定字段。"""
import argparse
import datetime
import json
from pathlib import Path
import re
import subprocess as sp
import sys

ROOT = Path('/home/cyj/combine32-compare')
RECIPE = ROOT/'recipe'
RUNTIME = Path('/home/cyj/verified32-sentinel/run-image.sh')


def occupancy():
    result = {}
    for device in range(8):
        try:
            probe = sp.run(['timeout', '7', 'npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=9)
            result[str(device)] = ('busy' if re.search(r'Process id\s*:\s*\d+', probe.stdout) else
                'idle' if probe.returncode == 0 and 'No process in device.' in probe.stdout else 'unknown')
        except sp.TimeoutExpired:
            result[str(device)] = 'unknown'
    return result


def setup():
    import make_bench
    make_bench.main()
    env = '''source /home/cyj/verified32-sentinel/env.sh
export MEGAMOE_MASTER_ADDR=7.248.102.65 GLOO_SOCKET_IFNAME=bond0.700
export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json HCCL_CONNECT_TIMEOUT=90
export HOME=/home/cyj/combine32-compare/home TMPDIR=/home/cyj/combine32-compare/tmp
export XDG_CACHE_HOME=/home/cyj/combine32-compare/cache XDG_CONFIG_HOME=/home/cyj/combine32-compare/config
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MAX_JOBS=3 USE_LIBUV=0
'''
    (ROOT/'recipe/run-env.sh').write_text(env)


def run(config):
    case = config['case']
    assert re.fullmatch(r'(sentinel|pr3)-32p-bs(32|64|128|256|512|1024)-[a-z0-9.-]+-(mte|urma)', case)
    rank, bs, phase = config['rank'], config['bs'], config['phase']
    assert rank in range(4) and bs in (32, 64, 128, 256, 512, 1024) and phase in ('smoke', 'perf', 'profile')
    assert config['backend'] in ('mte', 'urma') and case.endswith('-'+config['backend'])
    assert 1024 < config['port'] < 65535 and 0 < config['domain'] < 10000
    states = occupancy()
    result = dict(case_summary=True, case=case, node_rank=rank, checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), occupancy=states)
    if set(states.values()) != {'idle'}:
        return dict(result, status='NOT_IDLE', exit_code=3)
    output = ROOT/case/('node'+str(rank))
    if output.exists():
        return dict(result, status='EXISTING_RESULT_NOT_REPLAYED', exit_code=5)
    warmups, rounds = (10, 30) if phase == 'perf' else (2, 1) if phase == 'profile' else (1, 1)
    profile = phase != 'perf'
    import shlex
    args = ['bash', str(RECIPE/'run-case.sh'), str(ROOT), str(rank), case, str(config['port']), str(config['domain'])]
    script = 'set -eo pipefail\nsource '+shlex.quote(str(RECIPE/'run-env.sh'))+'\n'
    script += 'export MEGAMOE_BS='+str(bs)+' MEGAMOE_WARMUPS='+str(warmups)+' MEGAMOE_ROUNDS='+str(rounds)
    script += ' MEGAMOE_PROFILE='+str(int(profile))+' MEGAMOE_CHECK_OUTPUT='+str(int(profile))+'\n'
    script += shlex.join(args)+'\n'
    host_log = ROOT/'logs'/(case+'-node'+str(rank)+'.log')
    if host_log.exists():
        for attempt in range(1,100):
            backup=host_log.with_name(host_log.name+'.attempt'+str(attempt))
            if not backup.exists():
                host_log.rename(backup)
                break
        else:raise RuntimeError('HOST_LOG_BACKUP_LIMIT')
    with host_log.open('w') as log:
        execution = sp.run(['timeout','-k','20s','620s','bash',str(RUNTIME),'/bin/bash','-c',script],stdout=log,stderr=sp.STDOUT,timeout=650)
    mounts = sum('/home/cyj/verified32-sentinel/.image-run.' in row for row in Path('/proc/self/mountinfo').read_text().splitlines())
    result.update(exit_code=execution.returncode, temporary_mounts=mounts)
    if execution.returncode:
        logs = host_log.read_text(errors='replace')
        if (output/'run.log').exists():
            logs += '\n'+(output/'run.log').read_text(errors='replace')
        selected = [row[:350] for row in logs.splitlines() if any(word in row for word in
            ('fatal error:', 'AssertionError', 'RuntimeError:', 'Error:', 'OUTPUT_CHECK_FAILED', 'URMA_ROW_COUNT', 'ERROR]', 'TEST_EXIT', 'occupied or unknown', 'IMAGE_CLEANUP', 'image_cleanup'))]
        return dict(result, status='FAIL', diagnostics=selected[:6])
    assert mounts == 0, 'TEMPORARY_MOUNT_LEAK'
    return validate_result(config,result)


def validate_result(config,result):
    case=config['case']
    assert re.fullmatch(r'(sentinel|pr3)-32p-bs(32|64|128|256|512|1024)-[a-z0-9.-]+-(mte|urma)',case)
    rank,bs,phase=config['rank'],config['bs'],config['phase']
    assert rank in range(4) and bs in (32,64,128,256,512,1024) and phase in ('smoke','perf','profile')
    output=ROOT/case/('node'+str(rank))
    warmups,rounds=(10,30) if phase=='perf' else (2,1) if phase=='profile' else (1,1)
    profile=phase!='perf'
    assert (output/'exit').read_text().strip() == '0'
    validated, captured = 0, 0
    for global_rank in range(rank*8, rank*8+8):
        rows = json.loads((output/('rank%02d.json'%global_rank)).read_text())
        assert len(rows) == warmups+rounds
        assert all(r['rank']==global_rank and r['tokens']==bs and r['world_size']==32 and
                   r['urma']==(config['backend']=='urma') and r['sentinel']==case.startswith('sentinel-') for r in rows)
        assert all(r['duration_us']>0 and (not r['urma'] or r['urma_rows']==r['expected_urma_rows']) for r in rows)
        measured = [r for r in rows if r['measured']]
        assert len(measured)==rounds
        if profile:
            assert measured[-1]['profiled'] and measured[-1]['mismatch']==measured[-1]['nan']==measured[-1]['tail_mismatch']==0
            meta = json.loads((output/('rank%02d-phase.json'%global_rank)).read_text())
            assert meta['complete'] and meta['records']>0 and meta['dropped']==0 and meta['clock_alignment']==rows[-1]['alignment']
            captured += 1
        else:
            assert not any(r['profiled'] for r in rows)
        validated += 1
    return dict(result, status='PASS', ranks=validated, phase=phase, warmups=warmups, rounds=rounds, phase_traces=captured, output_checked=profile)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--setup', action='store_true')
    parser.add_argument('--idle', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    if args.setup:
        setup()
        return 0
    if args.idle:
        states = occupancy()
        print(json.dumps(dict(occupancy=states)))
        return 0
    if args.verify_json:
        config=json.loads(args.verify_json)
        result=validate_result(config,dict(case_summary=True,case=config['case'],node_rank=config['rank'],exit_code=0,verified_existing=True))
        print(json.dumps(result))
        return 0
    config = json.loads(args.config_json)
    result = run(config)
    print(json.dumps(result))
    return result['exit_code']


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps(dict(case_summary=True,status='ERROR',exit_code=1,error=type(error).__name__,detail=str(error)[:250])))
        sys.exit(1)
