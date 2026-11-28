"""续跑固定版本的18项UBX实验，将校验过的结果保存到用户Windows本机。

Run the retained EP32 token matrix on 83/86; preserve receipts, gate launches,
copy results to the operator's machine, and never mutate shared network settings.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import uuid

from token_matrix_completion_stats import summarize_case, write_report

HOSTS = ['90.90.93.83', '90.90.93.86']
REMOTE_ROOT = '/root/ubx-token-merge-matrix-d23ffa56'
ROOTS = [REMOTE_ROOT, '/root/ubx-token-matrix-completion-b62d45ee']
REVISION = '5dad797c1711f4208f5ac2ec873b1943f7d39be9'


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


class Matrix:
    def __init__(self, settings):
        assert os.name == 'nt', 'Run this entry in the green Windows Bridge'
        self.settings = settings
        self.output = Path(settings['output_dir'])
        resume = settings.get('resume_preparation', False) or settings.get('resume', False)
        self.output.mkdir(parents=True, exist_ok=resume)
        if resume:
            previous = json.loads((self.output / 'matrix-state.json').read_text(encoding='utf-8'))
            assert previous['status'] == 'STOPPED' and previous['hosts'] == HOSTS and previous['revision'] == REVISION
            if settings.get('resume_preparation'):
                assert all(c['state'] == 'PENDING' and 'run_id' not in c for c in previous['cases'])
            else:
                assert all(c['state'] in ['PENDING', 'PASS', 'FAIL'] for c in previous['cases'])
            shutil.copyfile(self.output / 'matrix-state.json', self.output / ('preparation-state-' + uuid.uuid4().hex[:10] + '.json'))
        assert shutil.disk_usage(self.output).free > 8 * 1024**3, 'Need 8 GiB of local free space'
        for name in ['archives', 'cases', 'receipts']:
            (self.output / name).mkdir(exist_ok=resume)
        key = Path.home() / '.ssh/id_ed25519_deploy'
        assert key.is_file(), 'Configured deploy private key is missing'
        self.ssh_prefix = ['ssh', '-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                           '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
                           '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']
        self.worker = Path(__file__).with_name('token_matrix_completion_worker.py').read_text()
        self.deadline = time.monotonic() + settings.get('total_seconds', 18000)
        self.rows = []
        self.state = dict(status='PREPARING', hosts=HOSTS, revision=REVISION,
                          source_worker_sha256=hashlib.sha256(self.worker.encode()).hexdigest(),
                          created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                          output_dir=str(self.output), event_includes_sleep=False, cases=[])
        for bs in [32, 64, 128]:
            for mt in [1, 2, 4]:
                for profile in (['off', 'on'] if mt != 2 else ['on', 'off']):
                    self.state['cases'].append(dict(bs=bs, mt=mt, profile=profile, state='PENDING'))
        if settings.get('resume'):
            self.state = previous
            self.state.update(status='PREPARING', event_includes_sleep=False)
            self.state.pop('error', None)
            self.state.pop('error_type', None)
            for case in self.state['cases']:
                if case['state'] == 'PASS':
                    summary, rows = summarize_case(case['local_case_directory'], case['config'])
                    case['summary'] = summary
                    self.rows.extend(rows)
        pointer = Path.cwd() / 'ubx-token-matrix-completion-progress.json'
        pointer.write_text(json.dumps({'output_dir': str(self.output), 'state_file': str(self.output / 'matrix-state.json')}))
        self.save()

    def save(self):
        self.state['updated_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        path = self.output / 'matrix-state.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.state, indent=2), encoding='utf-8')
        os.replace(temporary, path)

    def event(self, event, **fields):
        value = dict(event=event, time_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), **fields)
        with (self.output / 'events.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value) + '\n')

    def command(self, node, command):
        return self.ssh_prefix + ['root@' + HOSTS[node], command]

    def remote(self, node, config):
        config = dict(config, node=node, root=ROOTS[node], coordinator=HOSTS[0], gid_index=2 if node == 0 else 1)
        command = 'python3 - ' + shlex.quote(json.dumps(config))
        label = config.get('run_id', config['action']) + '-node%d' % node
        try:
            result = subprocess.run(self.command(node, command), input=self.worker, capture_output=True,
                                    text=True, timeout=config.get('timeout', 30) + 130)
            (self.output / 'receipts' / (label + '-' + config['action'] + '.stderr')).write_text(result.stderr)
            if result.returncode != 0:
                return dict(status='ERROR', reason='SSH_FAILED', exit_code=result.returncode, node=node)
            return json.loads(result.stdout)
        except Exception as exc:
            return dict(status='ERROR', reason=type(exc).__name__, node=node)

    def both(self, config):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(lambda node: self.remote(node, config), range(2)))

    def python(self, node, source, timeout=90):
        result = subprocess.run(self.command(node, 'python3 -'), input=source, capture_output=True,
                                text=True, timeout=timeout)
        (self.output / 'receipts' / ('setup-node%d-' % node + uuid.uuid4().hex[:8] + '.stderr')).write_text(result.stderr)
        assert result.returncode == 0, 'Remote setup failed on ' + HOSTS[node]
        return json.loads(result.stdout)

    def prepare(self):
        inventory = r'''import pathlib,json,hashlib,subprocess
root=pathlib.Path(ROOT)
o={'exists':root.exists(),'hostname':subprocess.check_output(['hostname'],text=True).strip()}
if root.exists():
 receipt=json.loads((root/'build-receipt.json').read_text())
 assert receipt['revision']==REV and receipt['status']=='PASS'
 for name,h in receipt['artifacts'].items():
  p=root/name;assert p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==h,name
 o.update(verified=True,revision=receipt['revision'],artifact_count=len(receipt['artifacts']),routes=receipt['routes'])
print(json.dumps(o))
'''
        prefixes = ['ROOT=' + repr(path) + '\nREV=' + repr(REVISION) + '\n' for path in ROOTS]
        source = self.python(0, prefixes[0] + inventory)
        assert source.get('verified'), 'Source deployment must already exist and be verified'
        target = self.python(1, prefixes[1] + inventory)
        if not target['exists']:
            package = self.output / 'archives/deployment.tar.gz'
            command = 'tar -czf - -C ' + shlex.quote(REMOTE_ROOT) + ' off on inputs build-receipt.json'
            with package.open('xb') as stream:
                result = subprocess.run(self.command(0, command), stdout=stream, stderr=subprocess.PIPE, timeout=240)
            assert result.returncode == 0 and package.stat().st_size > 0, 'Deployment archive creation failed'
            staging = ROOTS[1] + '.incoming-' + uuid.uuid4().hex[:12]
            self.python(1, 'from pathlib import Path;import json;p=Path(' + repr(staging) + ');p.mkdir();print(json.dumps({"created":True}))')
            with package.open('rb') as stream:
                result = subprocess.run(self.command(1, 'tar -xzf - -C ' + shlex.quote(staging)),
                                        stdin=stream, capture_output=True, timeout=240)
            assert result.returncode == 0, 'Deployment extraction failed; staging preserved'
            staged = self.python(1, 'ROOT=' + repr(staging) + '\nREV=' + repr(REVISION) + '\n' + inventory)
            assert staged.get('verified')
            move = 'from pathlib import Path;import json;s=Path(' + repr(staging) + ');d=Path(' + repr(ROOTS[1]) + ');assert not d.exists();s.rename(d);print(json.dumps({"published":True}))'
            self.python(1, move)
            target = self.python(1, prefixes[1] + inventory)
        assert target.get('verified') and source['routes'] == target['routes']
        self.state['deployment'] = [source, target]
        self.state['status'] = 'RUNNING'
        self.event('DEPLOYMENT_VERIFIED', results=[source, target])
        self.save()

    def wait_resources(self, case):
        while time.monotonic() < self.deadline:
            checks = self.both({'action': 'check'})
            case['last_resource_check'] = checks
            self.state['status'] = 'WAITING_FOR_RESOURCES'
            self.save()
            if all(row.get('ready') for row in checks):
                return
            if any(row.get('status') == 'ERROR' for row in checks):
                raise RuntimeError('Resource check indeterminate; no test launched')
            time.sleep(min(self.settings.get('poll_seconds', 300), max(0, self.deadline - time.monotonic())))
        raise TimeoutError('Resource monitoring deadline reached; completed cases preserved')

    def run_case(self, case):
        config = dict(action='run', profile=case['profile'], gated=True, capture=uuid.uuid4().hex,
                      run_id='completion-b%d-mt%d-%s-%s' % (case['bs'], case['mt'], case['profile'], uuid.uuid4().hex[:12]),
                      bs=case['bs'], mt=case['mt'], rounds=case.get('rounds', 15), warmup=case.get('warmup', 5), timeout=case.get('timeout', 560), stage_log=case.get('stage_log', False), diagnostic=case.get('diagnostic', False),
                      port=24000 + int(uuid.uuid4().hex[:4], 16) % 10000)
        case.update(state='RUNNING', run_id=config['run_id'], config=config)
        self.state['status'] = 'RUNNING'
        self.save()
        self.event('CASE_STARTED', config=config)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.remote, node, config) for node in range(2)]
            released = False
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                if any(f.done() for f in futures):
                    break
                gates = self.both({'action': 'gate', 'run_id': config['run_id']})
                if all(g.get('ready') for g in gates):
                    self.both({'action': 'gate', 'run_id': config['run_id'], 'signal': 'go'})
                    released = True
                    break
                time.sleep(1)
            if not released:
                self.both({'action': 'gate', 'run_id': config['run_id'], 'signal': 'abort'})
            while not all(f.done() for f in futures):
                if any(f.done() and f.result().get('status') != 'PASS' for f in futures):
                    self.both({'action': 'gate', 'run_id': config['run_id'], 'signal': 'abort'})
                    break
                time.sleep(1)
            results = [f.result() for f in futures]
        case['host_results'] = results
        self.event('CASE_EXECUTION_FINISHED', run_id=config['run_id'], results=results)
        if not all(r.get('status') == 'PASS' for r in results):
            case['state'] = 'FAIL'
            self.save()
            raise RuntimeError('Case failed; no subsequent experiments launched: ' + config['run_id'])
        assert results[0]['route_sha256'] == results[1]['route_sha256']
        case['state'] = 'EXPORT_PENDING'
        self.save()
        return config

    def download_case(self, config):
        destination = self.output / 'cases' / config['run_id']
        destination.mkdir(exist_ok=False)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(lambda n: self.remote(n, {'action': 'export', 'run_id': config['run_id'], 'timeout': 180}), range(2)))
        for node, receipt in enumerate(receipts):
            assert receipt.get('status') == 'PASS', 'Result archive preparation failed'
            archive = self.output / 'archives' / (config['run_id'] + '-node%d.tar.gz' % node)
            partial = archive.with_suffix('.part')
            with partial.open('xb') as stream:
                result = subprocess.run(self.command(node, 'cat -- ' + shlex.quote(receipt['archive'])),
                                        stdout=stream, stderr=subprocess.PIPE, timeout=240)
            assert result.returncode == 0 and partial.stat().st_size == receipt['bytes']
            assert digest(partial) == receipt['sha256'], 'Downloaded archive checksum mismatch'
            partial.rename(archive)
            target = destination / ('node%d' % node)
            target.mkdir()
            with tarfile.open(archive, 'r:gz') as tar:
                members = tar.getmembers()
                assert len(members) < 50000 and sum(m.size for m in members) < 4 * 1024**3
                for member in members:
                    path = PurePosixPath(member.name)
                    assert not path.is_absolute() and '..' not in path.parts and ':' not in member.name
                    assert member.isfile(), 'Result archives must contain regular data files only'
                    output = target.joinpath(*path.parts)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as source, output.open('xb') as sink:
                        shutil.copyfileobj(source, sink)
            (destination / ('archive-node%d.json' % node)).write_text(json.dumps(receipt, indent=2))
        return destination

    def collect(self, case, config):
        destination = self.download_case(config)
        summary, rows = summarize_case(destination, config)
        self.rows.extend(rows)
        case.update(state='PASS', summary=summary, local_case_directory=str(destination))
        self.event('CASE_VALIDATED_AND_SAVED', summary=summary)
        self.save()
        write_report(self.output, self.state, self.rows)

    def collect_failure(self, case):
        results = case.get('host_results', [])
        assert len(results) == 2 and all(len(r.get('ranks', [])) == 16 for r in results)
        assert all(rank.get('exit') is not None for result in results for rank in result['ranks']), 'Unknown worker termination'
        if not case.get('local_case_directory'):
            destination = self.download_case(case['config'])
            case['local_case_directory'] = str(destination)
        template = next(c['summary'] for c in self.state['cases'] if c['state'] == 'PASS')
        summary = {key: None for key in template}
        summary.update(bs=case['bs'], max_tokens=case['mt'], profiling=case['profile'],
                       status='TIMEOUT' if any(r.get('timed_out') for r in results) else 'FAIL',
                       ranks=32, warmup=5, measured_rounds=10, measured_rank_rounds=0,
                       failure_reason='No complete validated measurement set; see retained worker logs')
        case['summary'] = summary
        self.save()
        write_report(self.output, self.state, self.rows)

    def positive_control(self):
        control = dict(bs=32, mt=1, profile='off', rounds=4, warmup=2, timeout=120,
                       state='PENDING', diagnostic_only=True)
        self.state.setdefault('positive_controls', []).append(control)
        self.wait_resources(control)
        try:
            config = self.run_case(control)
        except RuntimeError:
            if all(row.get('ranks') for row in control.get('host_results', [])):
                control['local_case_directory'] = str(self.download_case(control['config']))
            self.save()
            raise RuntimeError('Previously passing BS32 positive control failed; remaining cases not launched')
        control['local_case_directory'] = str(self.download_case(config))
        control['state'] = 'PASS'
        self.event('POSITIVE_CONTROL_PASSED', run_id=config['run_id'])
        self.save()

    def run(self):
        try:
            self.prepare()
            if self.settings.get('positive_control'):
                self.positive_control()
            for case in self.state['cases']:
                if case['state'] == 'PASS':
                    continue
                if case['state'] == 'FAIL':
                    self.collect_failure(case)
                    continue
                self.wait_resources(case)
                try:
                    config = self.run_case(case)
                except RuntimeError:
                    if not self.settings.get('continue_after_case_failure') or case['state'] != 'FAIL':
                        raise
                    self.collect_failure(case)
                    self.positive_control()
                    continue
                self.collect(case, config)
            assert all(c['state'] in ['PASS', 'FAIL'] and c.get('summary') for c in self.state['cases'])
            passed = sum(c['state'] == 'PASS' for c in self.state['cases'])
            assert len(self.rows) == passed * 480
            self.state['status'] = 'COMPLETE' if passed == 18 else 'COMPLETE_WITH_FAILURES'
            self.save()
            write_report(self.output, self.state, self.rows)
            compact = [[c['bs'], c['mt'], c['profile'],
                        None if c['summary']['event_us_per_round_slowest_mean'] is None else round(c['summary']['event_us_per_round_slowest_mean'], 3),
                        None if c['summary']['device_span_us_per_round_slowest_mean'] is None else round(c['summary']['device_span_us_per_round_slowest_mean'], 3)]
                       for c in self.state['cases']]
            print(json.dumps(dict(status='PASS' if passed == 18 else 'FAIL', cases_attempted=18, cases_passed=passed, correct_rank_rounds=len(self.rows), hosts=HOSTS,
                                  output_dir=str(self.output), csv=str(self.output / 'summary.csv'),
                                  report=str(self.output / 'README.md'),
                                  columns=['BS', 'maxTokens', 'profiling', 'slowest_rank_event_mean_us', 'slowest_rank_device_span_mean_us'],
                                  rows=compact)))
            if passed != 18:
                raise SystemExit(1)
        except Exception as exc:
            self.state.update(status='STOPPED', error_type=type(exc).__name__, error=str(exc))
            self.save()
            write_report(self.output, self.state, self.rows)
            print(json.dumps({'status': 'FAIL', 'output_dir': str(self.output), 'error_type': type(exc).__name__,
                              'completed_cases': sum(c['state'] == 'PASS' for c in self.state['cases'])}))
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = parser.parse_args()
    Matrix(json.loads(args.args_file.read_text(encoding='utf-8-sig'))).run()


if __name__ == '__main__':
    main()
