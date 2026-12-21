"""Run 32P and 64P full5_distributed (f85b52e) verification & benchmark suite on 128P cluster."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = '/dev/shm/full5-f85b52e-20261221'
COMMIT = 'f85b52e238e451401e33733abbd1ff7da86a0f5a'
CTR_NAME = 'megamoe_hzy_p257'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


RUN_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shlex
import subprocess
import time

ROOT = Path(J_ROOT)
CTR_NAME = J_CTR
CANN = J_CANN
COMMIT = J_COMMIT
SSH_PORTS = {'7.248.102.53': '2222'}

A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]

WAIT_TIMEOUT_SECONDS = 1500
POLL_INTERVAL_SECONDS = 3
STABLE_RECHECK_SECONDS = 3
MAX_ATTEMPTS_PER_CASE = 2

CASES = [
    dict(name='ep32_bs256_f1', nnodes=4, tokens=256, local_experts=12, topk=6, shared=1,
         verify=1, warmup=3, iterations=13, clock_align=1, cold_l2=0, timeout=300),
    dict(name='ep32_bs1024_f1_cold', nnodes=4, tokens=1024, local_experts=12, topk=6, shared=1,
         verify=1, warmup=3, iterations=13, clock_align=1, cold_l2=1, timeout=300),
    dict(name='ep32_bs1024_f0_cold', nnodes=4, tokens=1024, local_experts=12, topk=6, shared=0,
         verify=1, warmup=3, iterations=13, clock_align=1, cold_l2=1, timeout=300),
    dict(name='ep64_bs256_f1', nnodes=8, tokens=256, local_experts=6, topk=6, shared=1,
         verify=1, warmup=5, iterations=25, clock_align=1, cold_l2=0, timeout=300),
    dict(name='ep64_bs1024_f1_cold', nnodes=8, tokens=1024, local_experts=6, topk=6, shared=1,
         verify=1, warmup=5, iterations=25, clock_align=1, cold_l2=1, timeout=300),
    dict(name='ep64_bs1024_f0_cold', nnodes=8, tokens=1024, local_experts=6, topk=6, shared=0,
         verify=1, warmup=5, iterations=25, clock_align=1, cold_l2=1, timeout=300),
]


def ssh_prefix(host, tty_disable=True):
    cmd = ['ssh']
    if tty_disable:
        cmd.append('-T')
    cmd += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in SSH_PORTS:
        cmd += ['-p', SSH_PORTS[host]]
    cmd.append('root@' + host)
    return cmd


def ssh_json(host, source, timeout=30):
    p = subprocess.run(
        ssh_prefix(host, tty_disable=True) + ['python3 -B -'],
        input=source, capture_output=True, text=True, timeout=timeout,
    )
    assert p.returncode == 0, 'ssh {} failed: {}'.format(host, (p.stderr or '')[-500:])
    return json.loads(p.stdout)


def podc_claimed():
    p = subprocess.run(
        ssh_prefix('7.248.102.57', tty_disable=False) + ['test -f /tmp/CLAIM_00870334'],
        capture_output=True, text=True, timeout=10,
    )
    return p.returncode == 0


def poll_all_128p():
    p = subprocess.run(['timeout', '45', '/home/hzy/check-npu-status.sh'],
                       capture_output=True, text=True, timeout=50)
    assert p.returncode in (0, 1, 3), 'check-npu-status.sh failed rc={}'.format(p.returncode)
    snap = json.loads(p.stdout)
    idle_hosts = set(snap.get('idle_whole_hosts', []))
    pod_idle = {
        pod: {'idle': info['idle'], 'total': info['hosts'] * 8, 'idle_hosts': len(info['idle_hosts'])}
        for pod, info in snap.get('pod_summary', {}).items()
    }
    return idle_hosts, pod_idle


def pick_placement(nnodes, valid_set, idle_set, allow_podc):
    avail = valid_set & idle_set
    c_avail = [h for h in C_HOSTS if h in avail] if allow_podc else []
    a_ok = set(A_HOSTS) <= avail
    b_ok = set(B_HOSTS) <= avail
    if nnodes == 4:
        if set(C_HOSTS[:4]) <= set(c_avail):
            return 'C32-57-60', list(C_HOSTS[:4])
        if set(C_HOSTS[4:]) <= set(c_avail):
            return 'C32-61-64', list(C_HOSTS[4:])
        if len(c_avail) >= 4:
            return 'C32-mixed', c_avail[:4]
        if b_ok:
            return 'B32', list(B_HOSTS)
        if a_ok:
            return 'A32', list(A_HOSTS)
        return None, None
    if nnodes == 8:
        if len(c_avail) == 8:
            return 'C64', list(C_HOSTS)
        if a_ok and b_ok:
            return 'A32+B32', list(A_HOSTS) + list(B_HOSTS)
        if b_ok and len(c_avail) >= 4:
            c4 = list(C_HOSTS[:4]) if set(C_HOSTS[:4]) <= set(c_avail) else (list(C_HOSTS[4:]) if set(C_HOSTS[4:]) <= set(c_avail) else c_avail[:4])
            return 'B32+C32', list(B_HOSTS) + c4
        if a_ok and len(c_avail) >= 4:
            c4 = list(C_HOSTS[:4]) if set(C_HOSTS[:4]) <= set(c_avail) else (list(C_HOSTS[4:]) if set(C_HOSTS[4:]) <= set(c_avail) else c_avail[:4])
            return 'A32+C32', list(A_HOSTS) + c4
        return None, None
    raise ValueError('Unsupported nnodes')


def pick_free_port(master_host, dom, base_start=29700):
    code = (
        'import json, socket\n'
        'for port in range(' + str(base_start) + ', ' + str(base_start + 150) + '):\n'
        '    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n'
        '    try:\n'
        '        s.bind(("0.0.0.0", port + ' + str(dom) + '))\n'
        '        s.close()\n'
        '        print(json.dumps({"port": port}))\n'
        '        raise SystemExit(0)\n'
        '    except OSError:\n'
        '        s.close()\n'
        'raise SystemExit(1)\n'
    )
    return int(ssh_json(master_host, code, timeout=15)['port'])


def wait_for_hosts(nnodes, valid_set, deadline, state, save):
    started = time.monotonic()
    last_claim_check = 0.0
    allow_podc = True
    while True:
        now = time.monotonic()
        if now - last_claim_check >= 15.0:
            allow_podc = not podc_claimed()
            last_claim_check = now
        idle_set, pod_idle = poll_all_128p()
        label, hosts = pick_placement(nnodes, valid_set, idle_set, allow_podc)
        if hosts is not None:
            time.sleep(STABLE_RECHECK_SECONDS)
            idle_set2, pod_idle2 = poll_all_128p()
            if set(hosts) <= idle_set2:
                return label, hosts, round(time.monotonic() - started, 1)
            pod_idle = pod_idle2
        rem = deadline - time.monotonic()
        state['last_pod_idle'] = pod_idle
        state['podc_claimed'] = (not allow_podc)
        state['active_wait_remaining_seconds'] = round(max(0.0, rem), 1)
        save()
        if rem <= 0:
            return None, None, round(time.monotonic() - started, 1)
        time.sleep(min(POLL_INTERVAL_SECONDS, max(0.0, rem)))


def run_one_case(case, hosts, host_env, port, domain, run_tag):
    master_addr = hosts[0]
    log_root = ROOT / 'logs' / run_tag
    dev_log_root = ROOT / 'device-logs' / run_tag

    def launch_node(item):
        node_rank, host = item
        h_ctr = host_env[host]['ctr']
        h_cann = host_env[host]['cann']
        node_dev_log = dev_log_root / ('node' + str(node_rank))
        inner = (
            'set -euo pipefail; '
            '. ' + h_cann + '/set_env.sh >/dev/null 2>&1; '
            'export LINGQULAB_TAG=lingquLab; '
            'export LD_LIBRARY_PATH=' + str(ROOT / 'tilexr-sdk/lib64') + ':' + h_cann + '/lib64:${LD_LIBRARY_PATH:-}; '
            'export ASCEND_PROCESS_LOG_PATH=' + str(node_dev_log) + '; '
            'mkdir -p ' + shlex.quote(str(log_root)) + ' ' + shlex.quote(str(node_dev_log)) + '; '
            'exec python3 -B ' + shlex.quote(str(ROOT / 'scripts/run_full5_distributed.py')) + ' '
            '--build-dir ' + shlex.quote(str(ROOT / 'build')) + ' '
            '--log-dir ' + shlex.quote(str(log_root)) + ' '
            '--nnodes ' + str(case['nnodes']) + ' '
            '--node-rank ' + str(node_rank) + ' '
            '--local-ranks 8 '
            '--master-addr ' + master_addr + ' '
            '--master-port ' + str(port) + ' '
            '--domain ' + str(domain) + ' '
            '--tokens ' + str(case['tokens']) + ' '
            '--local-experts ' + str(case['local_experts']) + ' '
            '--topk ' + str(case['topk']) + ' '
            '--shared ' + str(case['shared']) + ' '
            '--verify ' + str(case['verify']) + ' '
            '--warmup ' + str(case['warmup']) + ' '
            '--iterations ' + str(case['iterations']) + ' '
            '--clock-align ' + str(case['clock_align']) + ' '
            '--cold-l2 ' + str(case['cold_l2']) + ' '
            '--timeout ' + str(case['timeout'])
        )
        remote = (
            'if [ -f /etc/hccl_rootinfo.json ] && ! docker exec ' + shlex.quote(h_ctr) +
            ' test -f /etc/hccl_rootinfo.json; then docker cp /etc/hccl_rootinfo.json ' +
            shlex.quote(h_ctr) + ':/etc/hccl_rootinfo.json; fi && ' +
            shlex.join(['docker', 'exec', h_ctr, 'bash', '-c', inner])
        )
        p = subprocess.run(
            ssh_prefix(host, tty_disable=True) + [remote],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=case['timeout'] + 90,
        )
        parsed = None
        for blob in (p.stdout, p.stderr):
            s = (blob or '').strip()
            idx = s.find('{')
            if idx >= 0:
                try:
                    parsed = json.loads(s[idx:])
                    break
                except Exception:
                    pass
        err_tail = ''
        if p.returncode != 0 or not (parsed and parsed.get('status') == 'PASS'):
            # Fetch first failing rank log tail
            ld = (parsed or {}).get('log_dir', '')
            if ld:
                probe = (
                    'import glob, pathlib\n'
                    'logs = sorted(glob.glob(' + repr(ld + '/rank_*.log') + '))\n'
                    'out = []\n'
                    'for lp in logs:\n'
                    '    txt = pathlib.Path(lp).read_text(errors="replace")\n'
                    '    if "POOLED_FULL5_PASS" not in txt:\n'
                    '        out.append(pathlib.Path(lp).name + ": " + " | ".join(txt.splitlines()[-6:]))\n'
                    '        if len(out) >= 2: break\n'
                    'print("\\n".join(out))\n'
                )
                r2 = subprocess.run(ssh_prefix(host, tty_disable=True) + ['python3 -B -c ' + shlex.quote(probe)],
                                    capture_output=True, text=True, timeout=15)
                err_tail = (r2.stdout or '')[:600]
            if not err_tail:
                err_tail = ((p.stderr or '') + ' ' + (p.stdout or ''))[-500:]
        return dict(
            node_rank=node_rank, host=host, rc=p.returncode,
            result=parsed, err_tail=err_tail,
        )

    with ThreadPoolExecutor(max_workers=len(hosts)) as ex:
        node_results = list(ex.map(launch_node, enumerate(hosts)))

    all_pass = all(nr['rc'] == 0 and (nr['result'] or {}).get('status') == 'PASS' for nr in node_results)
    node0 = next((nr for nr in node_results if nr['node_rank'] == 0), {})
    summary = (node0.get('result') or {}).get('summary', {})
    failed_nodes = [
        dict(node_rank=nr['node_rank'], host=nr['host'], rc=nr['rc'],
             reason=(nr['result'] or {}).get('reason', ''), err_tail=nr['err_tail'])
        for nr in node_results
        if not (nr['rc'] == 0 and (nr['result'] or {}).get('status') == 'PASS')
    ]
    return all_pass, summary, failed_nodes


with open('/tmp/full5-f85b52e-run.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    offline = json.loads((ROOT / 'offline-state.json').read_text())
    assert offline.get('pass_'), 'offline-state not ready'
    host_env = offline['host_env']
    valid_set = set(host_env.keys())

    state = dict(
        stage='starting',
        pass_=False,
        commit=COMMIT,
        chosen_tilexr_sdk=offline.get('chosen_tilexr_sdk'),
        valid_host_count=len(valid_set),
        cases=[],
        skipped_or_failed=[],
    )

    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        tmp = ROOT / 'benchmark-state.tmp'
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(ROOT / 'benchmark-state.json')

    save()
    deadline_all = time.monotonic() + WAIT_TIMEOUT_SECONDS
    domain_counter = 0

    for case in CASES:
        cname = case['name']
        nnodes = case['nnodes']
        case_deadline = min(deadline_all, time.monotonic() + (900 if nnodes == 8 else 300))
        done = False
        last_fail = None
        for attempt in range(1, MAX_ATTEMPTS_PER_CASE + 1):
            state.update(stage='waiting_{}_a{}'.format(cname, attempt), active_case=cname)
            save()
            label, hosts, wait_s = wait_for_hosts(nnodes, valid_set, case_deadline, state, save)
            if hosts is None:
                last_fail = dict(case=cname, nnodes=nnodes, error='no_idle_{}p_within_wait'.format(nnodes * 8),
                                 last_pod_idle=state.get('last_pod_idle'))
                break
            dom = domain_counter
            domain_counter += 1
            port = pick_free_port(hosts[0], dom, 29700 + dom * 4)
            run_tag = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + cname + '-a' + str(attempt)
            state.update(stage='running_{}_a{}'.format(cname, attempt), active_placement=label, active_hosts=hosts, active_port=port, active_domain=dom)
            save()
            ok, summary, failed_nodes = run_one_case(case, hosts, host_env, port, dom, run_tag)
            if ok:
                state['cases'].append(dict(
                    name=cname, world=nnodes * 8, placement=label, hosts=hosts,
                    tokens=case['tokens'], local_experts=case['local_experts'],
                    topk=case['topk'], shared=case['shared'], cold_l2=case['cold_l2'],
                    warmup=case['warmup'], iterations=case['iterations'],
                    attempt=attempt, wait_seconds=wait_s, pass_=True,
                    summary=summary,
                ))
                save()
                done = True
                break
            last_fail = dict(case=cname, world=nnodes * 8, placement=label, hosts=hosts,
                             attempt=attempt, failed_nodes=failed_nodes[:3])
            if attempt < MAX_ATTEMPTS_PER_CASE:
                time.sleep(8)
        if not done and last_fail is not None:
            state['skipped_or_failed'].append(last_fail)
            save()
            # If 64P timed out waiting for idle 64P, skip remaining 64P cases cleanly instead of burning another 15 min
            if last_fail.get('error', '').startswith('no_idle_64p'):
                state['note'] = '64P wait window elapsed; completed cases preserved'
                break

    passed_32p = sum(1 for c in state['cases'] if c['world'] == 32 and c['pass_'])
    passed_64p = sum(1 for c in state['cases'] if c['world'] == 64 and c['pass_'])
    state['passed_32p_cases'] = passed_32p
    state['passed_64p_cases'] = passed_64p
    state['pass_'] = (passed_32p > 0 and len(state['skipped_or_failed']) == 0)
    state['stage'] = 'complete' if len(state['skipped_or_failed']) == 0 else 'partial_or_failed'
    try:
        _, pod_idle = poll_all_128p()
        state['postflight_pod_idle'] = pod_idle
    except Exception:
        pass
    save()
    print(json.dumps(state))
'''


def main():
    src = (
        RUN_JUMP
        .replace('J_ROOT', repr(ROOT))
        .replace('J_CTR', repr(CTR_NAME))
        .replace('J_CANN', repr(CANN))
        .replace('J_COMMIT', repr(COMMIT))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3400,
    )
    if p.returncode != 0:
        sys.stderr.write((p.stderr or '')[-1500:] + '\n' + (p.stdout or '')[-1500:])
        return 1
    sys.stdout.write(p.stdout)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
