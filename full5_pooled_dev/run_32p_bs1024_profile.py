"""Run 32P BS=1024 full5_distributed (99f2e41) unified 96-core profiling trace on 128P cluster."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ROOT = '/dev/shm/full5-99f2e41-20261221'
COMMIT = '99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b'
GREEN_OUT_DIR = Path(r'D:\7_server_check\crose-zone\full5-99f2e41-32p-bs1024-20261221')


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def scp_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/scp.exe'
    return str(p) if p.is_file() else (shutil.which('scp') or 'scp')


RUN_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time
import zipfile

ROOT = Path(J_ROOT)
COMMIT = J_COMMIT
SSH_PORTS = {'7.248.102.53': '2222'}

A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]

WAIT_TIMEOUT_SECONDS = 900
POLL_INTERVAL_SECONDS = 3
STABLE_RECHECK_SECONDS = 3
MAX_ATTEMPTS_PER_CASE = 2

CASES = [
    dict(name='ep32_bs1024_f1_cold_prof', nnodes=4, tokens=1024, local_experts=12, topk=6, shared=1,
         verify=1, warmup=3, iterations=13, clock_align=1, cold_l2=1, profile=1, timeout=300),
    dict(name='ep32_bs1024_f0_cold_prof', nnodes=4, tokens=1024, local_experts=12, topk=6, shared=0,
         verify=1, warmup=3, iterations=13, clock_align=1, cold_l2=1, profile=1, timeout=300),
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


def scp_from(host, src, dst):
    cmd = ['scp', '-r', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in SSH_PORTS:
        cmd += ['-P', SSH_PORTS[host]]
    cmd += ['root@{}:{}'.format(host, src), str(dst)]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)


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
    raise ValueError('Unsupported nnodes')


def pick_free_port(master_host, dom, base_start=29740):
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


def fetch_cluster_profiles(hosts, node_results, case_name):
    master_host = hosts[0]
    node0_res = next((nr.get('result') or {} for nr in node_results if nr['node_rank'] == 0), {})
    node0_log_dir = node0_res.get('log_dir', '')
    probe = (
        'import json, pathlib\n'
        'ld = pathlib.Path(' + repr(node0_log_dir) + ')\n'
        'txt = (ld / "rank_0.log").read_text(encoding="utf-8", errors="replace")\n'
        'marker = "==================== [FULL5 CLUSTER PROFILE"\n'
        'idx = txt.find(marker)\n'
        'report = txt[idx:] if idx >= 0 else ""\n'
        'end_idx = report.find("POOLED_FULL5_PASS")\n'
        'if end_idx >= 0:\n'
        '    report = report[:end_idx].strip()\n'
        'print(json.dumps({"report": report}))\n'
    )
    info = ssh_json(master_host, probe, timeout=20)
    dst_parent = ROOT / 'profiles' / case_name
    p_dst = dst_parent / 'profile'
    if p_dst.exists():
        subprocess.run(['rm', '-rf', str(p_dst)], check=True, timeout=15)
    p_dst.mkdir(parents=True, exist_ok=True)
    # Collect profile JSON/trace files from every participating node (rank0 + slowest_rank live on their own nodes)
    for nr in node_results:
        ld = (nr.get('result') or {}).get('log_dir', '')
        if not ld:
            continue
        pdir = ld + '/profile'
        ls_p = subprocess.run(
            ssh_prefix(nr['host']) + ['ls -1 ' + shlex.quote(pdir) + ' 2>/dev/null || true'],
            capture_output=True, text=True, timeout=15,
        )
        for fname in [x.strip() for x in (ls_p.stdout or '').splitlines() if x.strip()]:
            scp_from(nr['host'], pdir + '/' + fname, str(p_dst / fname))
    collected = sorted(fp.name for fp in p_dst.iterdir() if fp.is_file())
    zip_path = ROOT / 'profiles' / (case_name + '_profile.zip')
    if collected:
        with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(p_dst.iterdir()):
                if fp.is_file():
                    zf.write(fp, arcname=fp.name)
        z_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        z_bytes = zip_path.stat().st_size
    else:
        z_sha, z_bytes = '', 0
    return dict(
        profile_report=info['report'],
        profile_files=collected,
        jump_zip=str(zip_path) if z_bytes else '',
        zip_bytes=z_bytes,
        zip_sha256=z_sha,
    )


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
            '--profile ' + str(case['profile']) + ' '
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
    node0_res = node0.get('result') or {}
    summary = node0_res.get('summary', {})
    profile_info = {}
    if all_pass and node0_res.get('log_dir'):
        profile_info = fetch_cluster_profiles(hosts, node_results, case['name'])

    # Clean device logs on participant hosts to keep /dev/shm lean
    def cleanup_dev_logs(host):
        subprocess.run(ssh_prefix(host) + ['rm -rf ' + shlex.quote(str(dev_log_root))],
                       capture_output=True, text=True, timeout=15)
    with ThreadPoolExecutor(max_workers=len(hosts)) as ex:
        list(ex.map(cleanup_dev_logs, hosts))

    failed_nodes = [
        dict(node_rank=nr['node_rank'], host=nr['host'], rc=nr['rc'],
             reason=(nr['result'] or {}).get('reason', ''), err_tail=nr['err_tail'])
        for nr in node_results
        if not (nr['rc'] == 0 and (nr['result'] or {}).get('status') == 'PASS')
    ]
    return all_pass, summary, profile_info, failed_nodes


with open('/tmp/full5-99f2e41-prof.lock', 'a') as lock:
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
        tmp = ROOT / 'profile-state.tmp'
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(ROOT / 'profile-state.json')

    save()
    deadline_all = time.monotonic() + WAIT_TIMEOUT_SECONDS
    domain_counter = 10

    for case in CASES:
        cname = case['name']
        nnodes = case['nnodes']
        case_deadline = min(deadline_all, time.monotonic() + 450)
        done = False
        last_fail = None
        for attempt in range(1, MAX_ATTEMPTS_PER_CASE + 1):
            state.update(stage='waiting_{}_a{}'.format(cname, attempt), active_case=cname)
            save()
            label, hosts, wait_s = wait_for_hosts(nnodes, valid_set, case_deadline, state, save)
            if hosts is None:
                last_fail = dict(case=cname, nnodes=nnodes, error='no_idle_32p_within_wait',
                                 last_pod_idle=state.get('last_pod_idle'))
                break
            dom = domain_counter
            domain_counter += 1
            port = pick_free_port(hosts[0], dom, 29740 + dom * 4)
            run_tag = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + cname + '-a' + str(attempt)
            state.update(stage='running_{}_a{}'.format(cname, attempt), active_placement=label, active_hosts=hosts, active_port=port, active_domain=dom)
            save()
            ok, summary, profile_info, failed_nodes = run_one_case(case, hosts, host_env, port, dom, run_tag)
            if ok:
                state['cases'].append(dict(
                    name=cname, world=nnodes * 8, placement=label, hosts=hosts,
                    tokens=case['tokens'], local_experts=case['local_experts'],
                    topk=case['topk'], shared=case['shared'], cold_l2=case['cold_l2'],
                    warmup=case['warmup'], iterations=case['iterations'],
                    attempt=attempt, wait_seconds=wait_s, pass_=True,
                    summary=summary, **profile_info,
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

    state['pass_'] = (len(state['cases']) == len(CASES) and len(state['skipped_or_failed']) == 0)
    state['stage'] = 'complete' if state['pass_'] else 'partial_or_failed'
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
        .replace('J_COMMIT', repr(COMMIT))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src.encode('utf-8'), capture_output=True, timeout=1200,
    )
    if p.returncode != 0:
        sys.stderr.write(p.stderr.decode('utf-8', 'replace')[-1500:] + '\n' + p.stdout.decode('utf-8', 'replace')[-1500:])
        return 1
    out = p.stdout.decode('utf-8', 'replace')
    data = json.loads(out)
    # Download profile zips (cluster summary + Perfetto Chrome Trace JSONs) to Green PC
    GREEN_OUT_DIR.mkdir(parents=True, exist_ok=True)
    for case in data.get('cases', []):
        jzip = case.get('jump_zip')
        if jzip:
            dst = GREEN_OUT_DIR / Path(jzip).name
            r = subprocess.run(
                [
                    scp_exe(), '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                    '-P', '8120', f'root@7.221.134.132:{jzip}', str(dst),
                ],
                capture_output=True, timeout=120,
            )
            if r.returncode == 0 and dst.is_file():
                sha = hashlib.sha256(dst.read_bytes()).hexdigest()
                if sha == case.get('zip_sha256'):
                    case['green_pc_zip'] = str(dst)
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
