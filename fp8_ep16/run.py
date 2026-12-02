#!/usr/bin/env python3
"""Build pinned HT candidates, wait for two idle hosts, measure and collect traces.

The Bridge invokes this foreground controller with a JSON --args-file. Host
commands and rank logs remain green-local; stdout contains bounded summaries.
"""
import argparse
import concurrent.futures as futures
import csv
import hashlib
import importlib.util
import ipaddress
import json
import math
import os
from pathlib import Path
import random
import re
import shlex
import shutil
import statistics
import struct
import subprocess
import sys
import tarfile
import time

SESSION = '06b7ac66-d98e-4d80-a221-6f34cddfc1ca'
REVISIONS = {'multi': 'b57d03e611322216e00ea5513c068b89bf159f1c',
             'single': '05da5a59736dc69d18bf80041abad79b9b33d90e'}
HOSTS = ['public_fp8', 'public_fp8_1', 'public_fp8_2']
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
       '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']
SCP = ['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']


def dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def execute(argv, log, timeout=300, cwd=None):
    with Path(log).open('wb') as stream:
        p = subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout, cwd=cwd)
    if p.returncode:
        raise RuntimeError('command failed: exit ' + str(p.returncode) + '; log=' + str(log))
    return Path(log).read_text(encoding='utf-8', errors='replace')


def json_result(output):
    rows = [json.loads(line[len('RESULT_JSON='):]) for line in output.splitlines()
            if line.startswith('RESULT_JSON=')]
    if len(rows) != 1:
        raise ValueError('missing or ambiguous worker result')
    return rows[0]


def source_archive(root, variant):
    source = root / ('source-' + variant)
    source.mkdir()
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never')
    commands = [['git', 'init', str(source)],
                ['git', '-C', str(source), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'],
                ['git', '-C', str(source), 'fetch', '--depth=1', 'origin', REVISIONS[variant]],
                ['git', '-C', str(source), 'checkout', '--detach', 'FETCH_HEAD'],
                ['git', '-C', str(source), 'submodule', 'update', '--init', '--depth=1',
                 '3rdparty/spdlog', '3rdparty/picojson']]
    with (root / ('fetch-' + variant + '.log')).open('wb') as log:
        for command in commands:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=600)
    actual = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != REVISIONS[variant]:
        raise ValueError('candidate revision drift')
    submodules = subprocess.check_output(['git', '-C', str(source), 'submodule', 'status',
                                        '3rdparty/spdlog', '3rdparty/picojson'], text=True)
    if any(line[0] != ' ' for line in submodules.splitlines()):
        raise ValueError('submodule identity mismatch')
    archive = root / (variant + '.tar.gz')
    def select(info):
        return None if '.git' in Path(info.name).parts else info
    with tarfile.open(archive, 'w:gz', compresslevel=1) as tf:
        for child in sorted(source.iterdir()):
            if child.name != '.git':
                tf.add(child, arcname=child.name, filter=select)
    return {'sha256': sha(archive), 'submodules': submodules, 'revision': actual}


def make_cases():
    return [dict(id=name + '-chunk' + str(chunk), variant=variant, chunk=chunk,
                 dedicated=dedicated, final_blocks=24 if dedicated else 0)
            for name, variant, dedicated in [('multi-dedicated24', 'multi', 1),
                                              ('multi-reuse40', 'multi', 0),
                                              ('single-reuse40', 'single', 0)]
            for chunk in (512, 2048)]


def parse_samples(directory, iterations, case):
    rows = []
    for rank in range(16):
        path = directory / ('rank-' + str(rank)) / 'stdout.log'
        found = {}
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            if not line.startswith('world=16 rank=' + str(rank) + ' mode=pipeline '):
                continue
            values = dict(field.split('=', 1) for field in line.split() if '=' in field)
            index = int(values['round'])
            duration = float(values.get('acl_us', values.get('latency_us', 'nan')))
            if (index in found or not math.isfinite(duration) or duration <= 0 or
                    values.get('correctness') != 'pass' or values.get('dtype') != 'bf16' or
                    values.get('native') != 'true' or int(values['R']) != 32 or
                    int(values['B']) != (64 if case['dedicated'] else 40) or
                    int(values['F']) != case['final_blocks'] or
                    int(values['final_reduce_pipeline']) != case['dedicated'] or
                    int(values['visit_policy']) != 0 or int(values['rotate_start_by_chunk']) != 0):
                raise ValueError('incorrect/inconsistent sample: ' + str(path))
            found[index] = dict(rank=rank, device=rank % 8, iteration=index, round=index - 5,
                                acl_us=duration, timing_source='ACL event full pipeline')
        if sorted(found) != list(range(iterations)):
            raise ValueError('incomplete rank/round sample set: ' + str(path))
        rows.extend(found[index] for index in range(5, iterations))
    expected = 16 * (iterations - 5)
    if len(rows) != expected:
        raise ValueError('sample cardinality')
    slowest = [max((r for r in rows if r['iteration'] == i), key=lambda r: r['acl_us'])
               for i in range(5, iterations)]
    times = [r['acl_us'] for r in slowest]
    median = statistics.median(times)
    typical = min(slowest, key=lambda row: (abs(row['acl_us'] - median), row['iteration']))
    summary = dict(case=case['id'], min_us=min(times), max_us=max(times), median_us=median,
                   samples=len(rows), rounds=len(times), slowest_by_round_us=times,
                   typical_iteration=typical['iteration'], typical_slowest_rank=typical['rank'],
                   typical_slowest_us=typical['acl_us'], typical_distance_from_median_us=abs(typical['acl_us']-median))
    with (directory / 'rank-times.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    dump(directory / 'summary.json', summary)
    return summary


def records(path):
    """Stream the SDK format and reject dropped/incomplete/overflowed lanes."""
    with path.open('rb') as f:
        header = f.read(48)
        if len(header) != 48:
            raise ValueError('truncated profiling header')
        values = struct.unpack('<8sHHHHHBBI16sQ', header)
        if (values[0] != b'TXRPRF1\0' or values[1:8] != (1, 0, 48, 16, 24, 1, 0)
                or values[-1] != path.stat().st_size):
            raise ValueError('invalid SDK profiling header')
        seen = set()
        for _ in range(values[8]):
            sid, count, dropped, flags, size = struct.unpack('<IIIIQ', f.read(24))
            if sid in seen or dropped or flags != 1 or size != 24 + 16 * count:
                raise ValueError('invalid/incomplete profiling stream')
            seen.add(sid)
            data = []
            previous = 0
            for _ in range(count):
                cycle, event, reserved = struct.unpack('<QII', f.read(16))
                if not event or reserved or cycle < previous:
                    raise ValueError('invalid record')
                data.append((cycle, event)); previous = cycle
            yield sid, data
        if f.read(1):
            raise ValueError('profiling trailing bytes')


def export_trace(root, directory, case, summary, clock):
    """Keep all ranks and raw IDs; use trusted clock metadata or a raw-cycle axis."""
    source = root / 'source-multi'
    sys.path.insert(0, str(source / 'tests/moonep_combine_ht'))
    sys.path.insert(0, str(source / 'tools/profiling/python'))
    path = source / 'tests/moonep_combine_ht/perf_suite/common/profile_trace.py'
    spec = importlib.util.spec_from_file_location('ht_phase_labels', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    iteration = summary['typical_iteration']
    traces = directory / 'typical'; traces.mkdir()
    scale = float(clock['cycles_per_us']) if clock.get('cycles_per_us') else 1.0
    units = 'microseconds' if clock.get('cycles_per_us') else 'raw device cycles; one displayed us equals one cycle'
    output = traces / (case['id'] + '.perfetto.json')
    file_index = []
    with output.open('w', encoding='utf-8') as out, (traces / 'decoded_events.csv').open('w', newline='') as raw:
        out.write('{"displayTimeUnit":"ns","otherData":' + json.dumps(dict(clock=clock, axis=units,
                   rank_alignment='independent first-record origin; no cross-host global order asserted')) + ',"traceEvents":[')
        writer = csv.writer(raw); writer.writerow(['rank', 'aiv', 'event_id', 'cycle', 'axis_time', 'label'])
        comma = ''
        def emit(value):
            nonlocal comma
            out.write(comma + json.dumps(value, separators=(',', ':'))); comma = ','
        for rank in range(16):
            capture = directory / ('rank-' + str(rank)) / ('capture.rank' + str(rank) + '.round' + str(iteration) + '.records')
            streams = list(records(capture))
            expected = {(rank << 16) | core for core in range(64 if case['dedicated'] else 40)}
            if {sid for sid, _ in streams} != expected or any(not data for _, data in streams):
                raise ValueError('missing rank/AIV in typical capture')
            origin = min(data[0][0] for _, data in streams)
            for sid, data in streams:
                aiv = sid & 65535
                pending = {}
                for cycle, event in data:
                    label, source_file, tags = module.label(event)
                    ts = (cycle - origin) / scale
                    args = dict(event_id=event, event_hex=hex(event), cycle=cycle, source_file=source_file, **tags)
                    emit(dict(name='[' + str(event) + '] ' + label, ph='i', s='t', pid=rank, tid=aiv, ts=ts, args=args))
                    writer.writerow([rank, aiv, event, cycle, ts, label])
                    phase, begin = module.phase_boundary(label)
                    if event in (1, 2):
                        phase, begin = 'kernel', event == 1
                    key = (phase, source_file, tags.get('chunk'), tags.get('group'), tags.get('peer_slot'))
                    if phase and begin:
                        pending[key] = (cycle, event)
                    elif phase and key in pending:
                        start, first = pending.pop(key)
                        emit(dict(name='['+str(first)+'-'+str(event)+'] '+phase, ph='X', pid=rank, tid=aiv,
                                  ts=(start-origin)/scale, dur=(cycle-start)/scale,
                                  args=dict(begin_event_id=first, end_event_id=event, source_file=source_file, **tags)))
            file_index.append(dict(rank=rank, path=str(capture), bytes=capture.stat().st_size, sha256=sha(capture)))
        out.write(']}\n')
    dump(traces / 'selection.json', dict(case=case, summary=summary, clock=clock, axis=units,
                                       source_revision=REVISIONS[case['variant']], records=file_index))
    return dict(path=str(output), bytes=output.stat().st_size, sha256=sha(output),
                selected_iteration=iteration, slowest_rank=summary['typical_slowest_rank'], axis=units)


class Controller:
    def __init__(self, root, args):
        self.root, self.args = root, args
        self.source_root = root
        self.remote = '/home/ma-user/work/tilexr-cross-zone/' + SESSION + '/' + root.name
        self.worker = Path(__file__).with_name('worker.py')
        self.wait_budget = args.get('wait_seconds', 21600)
        self.bootstrap_retry = args.get('bootstrap_ipv4')
        self.state = dict(status='PREPARING', session=SESSION, revisions=REVISIONS, remote=self.remote,
                          green_output=str(root), completed_cases=[], traces=[], cases=make_cases())
        if args.get('resume_prepare') or args.get('resume_wait'):
            previous = json.loads((root / 'state.json').read_text(encoding='utf-8'))
            claims = {path.name for path in root.glob('*.claimed.json')}
            failed_smoke = 'smoke-multi-dedicated24-chunk512'
            retry_smoke = (self.bootstrap_retry and args.get('resume_wait') and
                           previous.get('current_run') == failed_smoke and
                           previous.get('pair') == ['public_fp8', 'public_fp8_1'] and
                           claims == {failed_smoke + '.claimed.json'})
            if (previous.get('session') != SESSION or previous.get('revisions') != REVISIONS or
                    previous.get('status') != 'STOPPED' or previous.get('completed_cases') or
                    previous.get('traces') or (claims and not retry_smoke)):
                raise RuntimeError('prepare-only recovery cannot resume claimed or completed NPU work')
            timed_out = (previous.get('error_type') == 'TimeoutError' and
                         previous.get('detail') == 'waiting for two fully idle eight-device hosts')
            if retry_smoke and len(previous.get('prepared', {})) < 2:
                # A failed validation may have removed the hosts from the ready set.
                for path in sorted(root.glob('recovery-evidence-*/state.json'), reverse=True):
                    archived = json.loads(path.read_text(encoding='utf-8'))
                    identity = ('session', 'revisions', 'remote', 'archives', 'routes_sha256', 'pair', 'current_run')
                    if (all(archived.get(key) == previous.get(key) for key in identity) and
                            all(host in archived.get('prepared', {}) for host in previous['pair'])):
                        previous['prepared'] = archived['prepared']
                        break
            if args.get('resume_wait') and (not (timed_out or retry_smoke) or len(previous.get('prepared', {})) < 2):
                raise RuntimeError('wait recovery requires an idle-wait timeout or failed smoke and ready builds')
            if self.bootstrap_retry:
                if not retry_smoke:
                    raise RuntimeError('bootstrap override requires the recorded failed smoke')
                self.bootstrap_retry = str(ipaddress.IPv4Address(self.bootstrap_retry))
            evidence = root / ('recovery-evidence-' + time.strftime('%Y%m%d-%H%M%S'))
            evidence.mkdir()
            shutil.copy2(root / 'state.json', evidence / 'state.json')
            for log in root.glob('*-prepare-setup.log'):
                shutil.copy2(log, evidence / log.name)
            self.state = previous
            self.state['status'] = 'PREPARING'
            self.state['recovery_evidence'] = str(evidence)
            self.state['remote'] = self.remote
            self.state.pop('error_type', None)
            self.state.pop('detail', None)
        self.save()

    def save(self):
        dump(self.root / 'state.json', self.state)

    def log(self, name):
        return self.root / (name + '.log')

    def remote_for(self, host):
        if host not in HOSTS:
            raise ValueError('host outside authorized inventory')
        return self.remote + '/hosts/' + host

    def scp_to(self, host, path, dest):
        execute(SCP + [str(path), host + ':' + dest], self.log('upload-' + host + '-' + Path(path).name), 300)

    def worker_call(self, host, action, config=None, timeout=60):
        # Use unique names under parallel calls; callers provide a per-host/action/run identity.
        tag = host + '-' + action + '-' + (config or {}).get('run_id', 'setup')
        base = self.remote_for(host)
        command = ['python3', base + '/worker.py', action, '--base', base]
        if config is not None:
            local = self.root / (tag + '.json'); dump(local, config)
            remote = base + '/' + tag + '.json'; self.scp_to(host, local, remote)
            command += ['--config', remote]
        output = execute(SSH + [host, shlex.join(command)], self.log(tag), timeout)
        return json_result(output)

    def deploy(self, host):
        base = self.remote_for(host)
        execute(SSH + [host, 'mkdir -p ' + shlex.quote(base)], self.log('mkdir-' + host), 30)
        for name in ('multi.tar.gz', 'single.tar.gz', 'routes.u8'):
            self.scp_to(host, self.root / name, base + '/' + name)
        self.scp_to(host, self.worker, base + '/worker.py')
        cfg = dict(revisions=REVISIONS, archives=self.state['archives'])
        return self.worker_call(host, 'prepare', cfg, timeout=7600)

    def validate_prepared(self, host, expected):
        self.scp_to(host, self.worker, self.remote_for(host) + '/worker.py')
        old_smoke = self.state['current_run'] if self.bootstrap_retry else None
        return self.worker_call(host, 'validate', dict(expected=expected, revisions=REVISIONS,
                                archives=self.state['archives'], routes_sha256=self.state['routes_sha256'],
                                old_smoke=old_smoke), timeout=300)

    def idle_hosts(self, hosts):
        def query(host):
            try:
                result = self.worker_call(host, 'occupancy')
                return host, result
            except Exception as e:
                return host, dict(all_idle=False, error_type=type(e).__name__)
        with futures.ThreadPoolExecutor(max_workers=3) as pool:
            states = dict(pool.map(query, hosts))
        self.state['last_occupancy'] = states
        self.state['last_probe_utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        self.save()
        return [host for host in hosts if states[host].get('all_idle')]

    def wait_idle(self, hosts, timeout, select_pair=False):
        started = time.monotonic()
        end = started + min(timeout, self.wait_budget)
        try:
            while True:
                idle = self.idle_hosts(hosts)
                if (select_pair and len(idle) >= 2) or len(idle) == len(hosts):
                    return idle[:2] if select_pair else hosts
                if time.monotonic() >= end:
                    raise TimeoutError('waiting for two fully idle eight-device hosts')
                time.sleep(5)
        finally:
            self.wait_budget = max(0, self.wait_budget - (time.monotonic() - started))
            self.state['remaining_wait_seconds'] = self.wait_budget
            self.save()

    def download(self, host, run_id, destination, iteration=None):
        index = self.worker_call(host, 'pack', dict(run_id=run_id, selected_iteration=iteration), timeout=600)
        archive = self.root / (host + '-' + run_id + ('-selected' if iteration is not None else '') + '.tar.gz')
        execute(SCP + [host + ':' + index['path'], str(archive)], self.log('download-' + host + '-' + run_id), 1200)
        if sha(archive) != index['sha256']:
            raise ValueError('download checksum mismatch')
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                target = (destination / member.name).resolve()
                if not target.is_relative_to(destination.resolve()):
                    raise ValueError('download path escape')
            tf.extractall(destination)
        return dict(path=str(archive), bytes=archive.stat().st_size, sha256=index['sha256'])

    def run(self, case, profile=False, smoke=False, suffix=''):
        pair = self.state['pair']
        self.state['status'] = 'WAITING_BEFORE_CASE'; self.state['current_case'] = case['id']; self.save()
        self.wait_idle(pair, self.args.get('wait_seconds', 21600))
        kind = 'smoke' if smoke else ('profile' if profile else 'performance')
        run_id = kind + '-' + case['id'] + suffix
        if smoke and self.bootstrap_retry:
            run_id += '-bootstrap-retry'
        cfg = dict(case=case, run_id=run_id, profile=profile, iterations=1 if smoke else 25,
                   case_timeout=1800, comm_id=self.state['bootstrap'], domain=209,
                   revision=REVISIONS[case['variant']])
        # A run ID is claimed once. Never retry a failed/unknown execution automatically.
        claim = self.root / (run_id + '.claimed.json')
        if claim.exists():
            raise RuntimeError('run already claimed; recovery required')
        dump(claim, cfg)
        self.state['status'] = 'RUNNING'; self.state['current_run'] = run_id; self.save()
        def launch(item):
            host, start = item
            return host, self.worker_call(host, 'run', dict(cfg, rank_start=start), timeout=1900)
        with futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(pool.map(launch, [(pair[0], 0), (pair[1], 8)]))
        self.state['last_run_outcomes'] = outcomes; self.save()
        if any(outcome.get('status') != 'COMPLETE' for outcome in outcomes.values()):
            raise RuntimeError('pair did not complete; no automatic replay')
        if smoke:
            destination = self.root / 'smoke'; destination.mkdir(exist_ok=True)
            for host in pair:
                self.download(host, run_id, destination)
            for rank in range(16):
                text = (destination / run_id / ('rank-'+str(rank)) / 'stdout.log').read_text(errors='replace')
                if not re.search(r'^world=16 rank=' + str(rank) + r' mode=pipeline round=0 .*correctness=pass$', text, re.M):
                    raise ValueError('smoke correctness marker missing')
            self.state['smoke'] = 'PASS'; self.save(); return
        destination = self.root / 'results'; destination.mkdir(exist_ok=True)
        archives = [self.download(host, run_id, destination) for host in pair]
        directory = destination / run_id
        summary = parse_samples(directory, 25, case)
        if profile:
            for host in pair:
                archives.append(self.download(host, run_id, destination, summary['typical_iteration']))
            clock = dict(cycles_per_us=self.args.get('cycles_per_us'), basis=self.args.get('clock_basis'))
            if not clock['cycles_per_us']:
                evidence = [self.state['prepared'][host] for host in pair]
                if all(item.get('clock_cycles_per_us') and item.get('clock_basis') for item in evidence) and len(
                        {item['clock_cycles_per_us'] for item in evidence}) == 1:
                    clock = dict(cycles_per_us=float(evidence[0]['clock_cycles_per_us']),
                                 basis=[item['clock_basis'] for item in evidence])
            trace = export_trace(self.source_root, directory, case, summary, clock)
            self.state['traces'].append(dict(case=case, summary=summary, trace=trace, archives=archives))
        else:
            self.state['completed_cases'].append(dict(case=case, summary=summary, archives=archives))
        self.save()

    def main(self):
        if self.args.get('resume_prepare') or self.args.get('resume_wait'):
            for variant in REVISIONS:
                if sha(self.root / (variant + '.tar.gz')) != self.state['archives'][variant]['sha256']:
                    raise ValueError('saved source archive changed')
            if sha(self.root / 'routes.u8') != self.state['routes_sha256']:
                raise ValueError('saved route fixture changed')
        else:
            self.state['archives'] = {variant: source_archive(self.root, variant) for variant in REVISIONS}
            rng = random.Random(20261201)
            with (self.root / 'routes.u8').open('wb') as stream:
                for _ in range(16 * 8192):
                    stream.write(bytes(rng.sample(range(256), 6)))
            self.state['routes_sha256'] = sha(self.root / 'routes.u8')
        self.save()
        prepared, failures = {}, {}
        with futures.ThreadPoolExecutor(max_workers=3) as pool:
            if self.args.get('resume_wait'):
                saved = dict(self.state['prepared'])
                hosts = self.state['pair'] if self.bootstrap_retry else HOSTS
                jobs = {pool.submit(self.validate_prepared, host, saved[host]): host
                        for host in hosts if host in saved}
            else:
                jobs = {pool.submit(self.deploy, host): host for host in HOSTS}
            for job in futures.as_completed(jobs):
                host = jobs[job]
                try:
                    prepared[host] = job.result()
                except Exception as e:
                    failures[host] = dict(error_type=type(e).__name__, detail=str(e)[-800:])
                self.state.update(prepared=prepared, preparation_failures=failures); self.save()
        if len(prepared) < 2:
            raise RuntimeError('fewer than two hosts have both pinned builds ready')
        self.state['status'] = 'WAITING_FOR_PAIR'; self.save()
        eligible = [host for host in HOSTS if host in prepared]
        pair = self.wait_idle(eligible, self.args.get('wait_seconds', 21600), select_pair=True)
        if (prepared[pair[0]].get('ipv4') == prepared[pair[1]].get('ipv4') or
                prepared[pair[0]]['hostname'] == prepared[pair[1]]['hostname']):
            raise ValueError('aliases do not identify distinct hosts')
        ip = self.bootstrap_retry or prepared[pair[0]]['ipv4'][0]
        self.state.update(pair=pair, bootstrap=ip + ':29600', rank_mapping={pair[0]: list(range(8)), pair[1]: list(range(8,16))})
        self.save()
        self.run_matrix()

    def run_matrix(self, suffix=''):
        self.run(make_cases()[0], smoke=True, suffix=suffix)
        for case in make_cases():
            self.run(case, suffix=suffix)
        for case in make_cases():
            if case['chunk'] == 512:
                self.run(case, profile=True, suffix=suffix)
        if len(self.state['completed_cases']) != 6 or len(self.state['traces']) != 3:
            raise ValueError('incomplete matrix or trace set')
        self.state['status'] = 'COMPLETE'; self.save()
        report = self.root / 'report.md'
        lines = ['# Combine HT EP16 comparison', '', 'Timing: ACL event enclosing full pipeline; 5 warmups + 20 measured rounds.',
                 'Each round uses max across 16 ranks; min/median/max aggregate those 20 maxima.',
                 'Performance passes have no capture; typical traces use a separate 5+20 fully instrumented pass.',
                 'Trace selection is nearest the median of its own profiling pass, not the uninstrumented pass.',
                 '', '| Case | Min us | Median us | Max us |', '|---|---:|---:|---:|']
        for result in self.state['completed_cases']:
            s = result['summary']; lines.append('| {case} | {min_us} | {median_us} | {max_us} |'.format(**s))
        lines += ['', '## Traces', 'All three use chunk512, the same route SHA and pair, and all 16 ranks.']
        for trace in self.state['traces']:
            lines += [json.dumps(trace['trace'])]
        report.write_text('\n'.join(lines)+'\n', encoding='utf-8')
        print(json.dumps(dict(status='COMPLETE', pair=self.state['pair'], green_output=str(self.root), remote=self.remote,
                              revisions=REVISIONS, route_sha256=self.state['routes_sha256'],
                              cases=[item['summary'] for item in self.state['completed_cases']],
                              traces=[item['trace'] for item in self.state['traces']]), ensure_ascii=True), flush=True)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--args-file', type=Path, required=True)
    options = parser.parse_args()
    args = json.loads(options.args_file.read_text(encoding='utf-8'))
    # Some callers provide a wrapper; Bridge normally supplies execution.args itself.
    if 'args' in args and isinstance(args['args'], dict):
        args = args['args']
    if args.get('resume_prepare') or args.get('resume_wait'):
        name = args.get('resume_prepare') or args['resume_wait']
        if not re.fullmatch(r'fp8-ep16-\d{8}-\d{6}', name):
            raise ValueError('invalid prepare recovery directory')
        root = Path.cwd() / name
        if not root.is_dir():
            raise ValueError('prepare recovery directory missing')
    else:
        root = Path.cwd() / ('fp8-ep16-' + time.strftime('%Y%m%d-%H%M%S'))
        root.mkdir(exist_ok=False)
    controller = Controller(root, args)
    try:
        controller.main()
    except Exception as e:
        controller.state.update(status='STOPPED', error_type=type(e).__name__, detail=str(e)[-1000:])
        controller.save()
        print(json.dumps(dict(status='STOPPED', error_type=type(e).__name__, detail=str(e)[-1000:],
                              green_output=str(root), remote=controller.remote,
                              completed_cases=controller.state['completed_cases'],
                              preparation_failures=controller.state.get('preparation_failures', {})), ensure_ascii=True))
        sys.exit(1)


if __name__ == '__main__':
    main()
