"""Search EP16 RDMA ratios, checkpoint each measurement and retain verified traces."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile

from run import ssh
from run_and_save import DEST, save_trace

HERE = Path(__file__).resolve().parent
SIZES = (128, 256, 512)
RATES = range(40, 81, 5)  # Integer units of 0.5%.
MAX_ATTEMPTS = 4  # Initial measurement and up to three retries.
MAX_SKEW_US = 1.0


def percent(rate):
    return rate // 2 if rate % 2 == 0 else rate / 2


def write_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def refine(rates):
    return sorted({rate for center in rates for rate in range(max(40, center - 5), min(80, center + 5) + 1)}
                  - set(RATES))


class Benchmark:
    def __init__(self, revision, directory):
        self.revision = revision
        self.directory = directory
        self.destination = DEST / revision[:7]
        self.used = set()

    def inventory(self):
        code = '''from pathlib import Path
import json, re, sys
rows=[]
for mode,root in zip(('full','core-total'),sys.argv[1:]):
    for path in Path(root).glob('bs*-rdma*'):
        match=re.match(r'bs(128|256|512)-(full|core-total)-rdma([0-9]+(?:\\.[05])?)-(\\d+)(?:$|-)',path.name)
        if match and match.group(2)==mode:
            rows.append([mode,int(float(match.group(3))*2),int(match.group(4))])
print(json.dumps(rows))
'''
        root = '/root/ubx-ep16-hybrid-' + self.revision[:12]
        result = ssh(['python3', '-', root, root+'-core-total'], self.directory/'inventory.log',
                     timeout=60, data=code.encode())
        if result.returncode:
            raise RuntimeError('benchmark inventory unavailable')
        self.used.update(tuple(row) for row in json.loads(result.stdout))

    def archive(self, trial):
        folder = self.destination
        if trial['mode'] == 'core-total':
            folder /= 'core-total'
        return folder / f"attempt-{trial['attempt']}"

    def reserve(self, rate, mode, previous):
        for attempt in range(10, 100):
            key = (mode, rate, attempt)
            if key in self.used or any((t['mode'], t['rate'], t['attempt']) == key for t in previous):
                continue
            folder = self.archive(dict(mode=mode, attempt=attempt))
            if (folder/f'rdma{percent(rate)}-attempt-{attempt}.json').exists() or any(
                    folder.glob(f'bs*-rdma{percent(rate)}.last.trace.json')):
                continue
            self.used.add(key)
            return attempt
        raise RuntimeError('no free benchmark attempt numbers for the ratio')

    def receipt(self, trial):
        folder = self.archive(trial)
        ratio = percent(trial['rate'])
        receipt = folder/f"rdma{ratio}-attempt-{trial['attempt']}.json"
        if not receipt.is_file():
            return None
        report = json.loads(receipt.read_text(encoding='utf-8'))
        if (report['revision'], report['percent'], report['profile_mode']) != (
                self.revision, ratio, trial['mode']):
            raise RuntimeError('benchmark receipt identity mismatch')
        row, = report['results']
        if row['bs'] != trial['bs']:
            raise RuntimeError('benchmark receipt BS mismatch')
        if row.get('passed'):
            trace = folder/f"bs{trial['bs']}-rdma{ratio}.last.trace.json"
            if not trace.is_file() or hashlib.sha256(trace.read_bytes()).hexdigest() != row['trace_sha']:
                raise RuntimeError('saved benchmark trace hash mismatch')
            row['trace_path'] = str(trace)
        return row

    def run(self, trial):
        request = dict(revision=self.revision, sizes=[trial['bs']], percent=percent(trial['rate']),
                       profile_mode=trial['mode'], attempt=trial['attempt'], archive_attempt=True)
        with tempfile.TemporaryDirectory(prefix='ratio-', dir=self.directory) as temporary:
            path = Path(temporary)/'args.json'
            path.write_text(json.dumps(request), encoding='utf-8')
            log = self.directory/f"bs{trial['bs']}-{trial['mode']}-rdma{request['percent']}-{trial['attempt']}.log"
            with log.open('wb') as output:
                # The child has its own bounded execution and trace-copy timeouts.
                subprocess.run([sys.executable, str(HERE/'run_and_save.py'), '--args-file', str(path)],
                               cwd=self.directory, stdout=output, stderr=output, timeout=2200)
        return self.receipt(trial)

    def recover(self, trial):
        row = self.receipt(trial)
        if row is not None:
            return row
        # Recover only a fully produced summary/trace. Never relaunch an uncertain attempt.
        root = '/root/ubx-ep16-hybrid-' + self.revision[:12]
        if trial['mode'] == 'core-total':
            root += '-core-total'
        source = (HERE/'run_remote.py').read_text(encoding='utf-8')
        summary_code = 'summary = json.loads' + source.split('summary = json.loads', 1)[1]
        code = '''from pathlib import Path
from collections import defaultdict
import hashlib,json,re,sys
root=Path(sys.argv[1]); revision,batch,selection,attempt,profile_mode=sys.argv[2:]
percent=float(selection) if '.' in selection else int(selection)
bound_peer=False
case=root/f'bs{batch}-{profile_mode}-rdma{selection}-{attempt}'
if not all((case/name).is_file() for name in ('summary.json','dispatch.last.trace.json')):
    print('{}'); raise SystemExit(0)
cleanup_path=root/(case.name+'-cleanup.json')
cleanup=json.loads(cleanup_path.read_text()) if cleanup_path.is_file() else {}
''' + summary_code
        log = self.directory/'recovery.log'
        result = ssh(['python3', '-', root, self.revision, str(trial['bs']),
                      str(percent(trial['rate'])), str(trial['attempt']), trial['mode']],
                     log, timeout=90, data=code.encode())
        if result.returncode:
            raise RuntimeError('interrupted benchmark recovery failed')
        row = json.loads(result.stdout)
        if not row:
            raise RuntimeError('interrupted benchmark has no completed receipt; inspect its remote status before resuming')
        if row.pop('revision') != self.revision or row['bs'] != trial['bs'] or row['percent'] != percent(trial['rate']):
            raise RuntimeError('recovered benchmark identity mismatch')
        folder = self.archive(trial)
        folder.mkdir(parents=True, exist_ok=True)
        save_trace(row, folder, log)
        row['passed'] = True
        write_json(folder/f"rdma{percent(trial['rate'])}-attempt-{trial['attempt']}.json",
                   dict(revision=self.revision, profile_mode=trial['mode'], percent=percent(trial['rate']),
                        trace_dir=str(folder), results=[row]))
        return self.receipt(trial)


class Search:
    def __init__(self, revision, directory, benchmark):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = directory/'state.json'
        self.benchmark = benchmark
        config = dict(revision=revision, sizes=list(SIZES), coarse=list(RATES),
                      fine_step_percent=0.5, refine_radius_percent=2.5, finalists=3,
                      repetitions=3, max_attempts=MAX_ATTEMPTS, max_skew_us=MAX_SKEW_US)
        self.state = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else dict(
            config=config, trials=[], route_hashes={}, best={})
        if self.state['config'] != config:
            raise RuntimeError('search checkpoint configuration mismatch')
        self.trials = self.state['trials']
        self.save()

    def save(self):
        write_json(self.path, self.state)

    def finish(self, trial, row):
        if row is None:
            raise RuntimeError('measurement receipt missing; resume after checking the interrupted attempt')
        trial['result'] = row
        trial['status'] = 'failed'
        if row.get('passed'):
            digest = row['route_sha256']
            expected = self.state['route_hashes'].setdefault(str(trial['bs']), digest)
            if digest != expected:
                trial['status'] = 'route-mismatch'
                self.save()
                raise RuntimeError('route fixture changed during search')
            if not (math.isfinite(row['rank_mean_us']) and row['rank_mean_us'] > 0 and
                    math.isfinite(row['skew_us']) and 0 <= row['skew_us'] <= MAX_SKEW_US):
                trial['status'] = 'timing-invalid'
            else:
                trial['status'] = 'valid'
        self.save()
        if not row.get('passed') and row.get('build_status') != 'complete 0':
            raise RuntimeError('benchmark build or transport failed')

    def measure(self, bs, rate, phase, sample=0, mode='core-total'):
        key = dict(bs=bs, rate=rate, phase=phase, sample=sample, mode=mode)
        while True:
            previous = [trial for trial in self.trials if all(trial[k] == v for k, v in key.items())]
            valid = next((trial for trial in previous if trial['status'] == 'valid'), None)
            if valid is not None:
                return valid['result']
            if any(trial['status'] == 'route-mismatch' for trial in previous):
                raise RuntimeError('route fixture changed during search')
            if any(trial['status'] == 'pending' for trial in previous):
                trial = next(trial for trial in previous if trial['status'] == 'pending')
                self.finish(trial, self.benchmark.recover(trial))
                continue
            if len(previous) >= MAX_ATTEMPTS:
                return None
            trial = dict(key, attempt=self.benchmark.reserve(rate, mode, self.trials), status='pending')
            self.trials.append(trial)
            self.save()
            self.finish(trial, self.benchmark.run(trial))

    def sweep(self, bs, rates, phase):
        measured = {}
        for rate in rates:
            row = self.measure(bs, rate, phase)
            if row is not None:
                measured[rate] = row['rank_mean_us']
        return measured

    def run(self):
        self.benchmark.inventory()
        for bs in SIZES:
            if str(bs) in self.state['best']:
                continue
            coarse = self.sweep(bs, RATES, 'coarse')
            if not coarse:
                raise RuntimeError(f'BS{bs}: no valid coarse measurements')
            ranked = sorted(coarse, key=lambda rate: (coarse[rate], rate))
            fine = self.sweep(bs, refine(ranked[:2]), 'fine')
            measured = {**coarse, **fine}
            finalists = sorted(measured, key=lambda rate: (measured[rate], rate))[:3]
            scores = []
            for rate in finalists:
                rows = [self.measure(bs, rate, 'confirm', sample) for sample in range(3)]
                if all(row is not None for row in rows):
                    scores.append((statistics.median(row['rank_mean_us'] for row in rows), rate))
            if not scores:
                raise RuntimeError(f'BS{bs}: no fully confirmed candidates')
            median, winner = min(scores)
            full = self.measure(bs, winner, 'winner', mode='full')
            if full is None:
                raise RuntimeError(f'BS{bs}: winner full-profile measurement failed')
            self.state['best'][str(bs)] = dict(bs=bs, percent=percent(winner), rank_mean_us=median,
                full_rank_mean_us=full['rank_mean_us'], full_trace=full['trace_path'],
                confirmed=[dict(percent=percent(rate), rank_mean_us=score) for score, rate in sorted(scores)],
                coarse_valid=len(coarse), fine_valid=len(fine), fine_requested=len(refine(ranked[:2])))
            self.save()
        return list(self.state['best'].values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    search_id = args.get('search_id', 'bs128-256-512-rdma20-40')
    assert re.fullmatch(r'[a-f0-9]{40}', revision)
    assert re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', search_id)
    directory = (DEST/revision[:7]/'ratio-search'/search_id).resolve()
    search = Search(revision, directory, Benchmark(revision, directory))
    try:
        best = search.run()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(revision=revision, state=str(search.path), best=list(search.state['best'].values()),
                              error=type(error).__name__+': '+str(error))))
        return 1
    print(json.dumps(dict(revision=revision, state=str(search.path), best=best,
                          trials=len(search.trials)), separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
