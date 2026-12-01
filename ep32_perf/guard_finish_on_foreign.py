"""Guard one isolated experiment with user-authorized finish-on-runtime-foreign policy.

Pre-launch requires verified 16-card idle + health + fault-free admission.
Once launched, if finish_on_runtime_foreign is enabled and all cards remain
healthy and fault-free, newly appearing foreign_device_process (or transient
unverifiable foreign PID) is recorded as runtime contention without aborting
the in-flight run, allowing normal completion and own-only pidfd cleanup.
Real health/fault/probe failures, launcher timeouts, and explicit coordinator
stops still abort immediately. OwnedSession is unchanged.
"""
import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def proc_stat(pid):
    data = (Path('/proc') / str(pid) / 'stat').read_text()
    fields = data[data.rfind(')') + 2:].split()
    return dict(pid=pid, state=fields[0], ppid=int(fields[1]),
                pgid=int(fields[2]), sid=int(fields[3]), start_ticks=int(fields[19]))


def tagged(pid, nonce):
    try:
        fields = (Path('/proc') / str(pid) / 'environ').read_bytes().split(b'\0')
        return ('DEEPEP_CANN93_EXPERIMENT=' + nonce).encode() in fields
    except OSError:
        return False


class OwnedSession:
    def __init__(self, process, nonce, event):
        self.process = process
        self.nonce = nonce
        self.event = event
        root = proc_stat(process.pid)
        if root['pgid'] != process.pid or root['sid'] != process.pid:
            raise RuntimeError('Launcher is not an isolated session leader')
        self.root = root
        self.handles = {}
        self.lock = threading.Lock()
        self.capture(root)

    def belongs(self, row):
        known_root = (row['pid'] == self.root['pid'] and
                      row['start_ticks'] == self.root['start_ticks'])
        return (row['state'] != 'Z'
                and row['start_ticks'] >= self.root['start_ticks']
                and (known_root or tagged(row['pid'], self.nonce)))

    def capture(self, row):
        pid = row['pid']
        if not self.belongs(row):
            return False
        with self.lock:
            old = self.handles.get(pid)
            if old and old[0]['start_ticks'] == row['start_ticks']:
                return True
            fd = os.pidfd_open(pid)
            again = proc_stat(pid)
            if again['start_ticks'] != row['start_ticks'] or not self.belongs(again):
                os.close(fd)
                return False
            if old:
                os.close(old[1])
            self.handles[pid] = (again, fd)
            self.event('owned_process', identity=again)
        return True

    def is_owned_pid(self, pid):
        try:
            return self.capture(proc_stat(pid))
        except (OSError, ValueError):
            return False

    def active(self):
        owned, unknown = [], []
        for p in Path('/proc').iterdir():
            if not p.name.isdigit():
                continue
            try:
                row = proc_stat(int(p.name))
                if row['state'] == 'Z' or row['start_ticks'] < self.root['start_ticks']:
                    continue
                if self.capture(row):
                    owned.append(row)
                elif row['sid'] == self.root['sid']:
                    unknown.append(row)
            except (OSError, ValueError):
                continue
        return owned, unknown

    def send(self, sig):
        owned, unknown = self.active()
        signaled = []
        # Each pidfd pins a particular process, preventing PID-reuse signals.
        with self.lock:
            for row in owned:
                original, fd = self.handles[row['pid']]
                if original['start_ticks'] != row['start_ticks']:
                    continue
                try:
                    signal.pidfd_send_signal(fd, sig)
                    signaled.append(row['pid'])
                except ProcessLookupError:
                    pass
        self.event('owned_session_signal', signal=int(sig), pids=signaled,
                   unknown_session_members_not_signaled=unknown)
        return unknown

    def stop(self, grace):
        self.send(signal.SIGTERM)
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            owned, unknown = self.active()
            if not owned:
                return not unknown
            time.sleep(.1)
        self.send(signal.SIGKILL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            owned, unknown = self.active()
            if not owned:
                return not unknown
            time.sleep(.1)
        return False


def process_pids(text):
    pids = {int(p) for p in re.findall(
        r'(?im)^\s*(?:Process\s*ID|PID)\s*:\s*(\d+)\b', text)}
    column = None
    for line in text.splitlines():
        cells = [s.strip() for s in line.strip().strip('|').split('|')]
        for i, cell in enumerate(cells):
            if re.fullmatch(r'process\s*id|pid', cell, re.I):
                column = i
                break
        else:
            if column is not None and len(cells) > column and cells[column].isdigit():
                pids.add(int(cells[column]))
    return sorted(pids)


def _nonce_matches(pid, nonce):
    fields = (Path('/proc') / str(pid) / 'environ').read_bytes().split(b'\0')
    return ('DEEPEP_CANN93_EXPERIMENT=' + nonce).encode() in fields


def _pid_observation(owner, pid):
    """Observe current identity; cached PIDs never establish ownership by themselves."""
    result = dict(pid=pid, started_utc=utc(), started_monotonic=time.monotonic(),
                  identity=None, nonce_matches=None, cached_start_ticks=None)

    def finish(kind, reason):
        result.update(classification=kind, reason=reason,
                      finished_utc=utc(), finished_monotonic=time.monotonic())
        return result

    try:
        cached_tick = None
        if owner is not None:
            with owner.lock:
                known = owner.handles.get(pid)
                cached_tick = known[0]['start_ticks'] if known else None
        result['cached_start_ticks'] = cached_tick
        row = proc_stat(pid)
        result['identity'] = row
        if cached_tick is not None and cached_tick != row['start_ticks']:
            try:
                result['nonce_matches'] = _nonce_matches(pid, owner.nonce)
            except OSError as exc:
                result['nonce_read_error'] = type(exc).__name__
            return finish('foreign', 'PID_REUSED')
        if row['state'] == 'Z':
            return finish('unknown', 'PROCESS_ZOMBIE')
        if owner is None:
            return finish('foreign', 'NO_ACTIVE_OWNER')
        nonce_ok = _nonce_matches(pid, owner.nonce)
        result['nonce_matches'] = nonce_ok
        known_root = (pid == owner.root['pid']
                      and row['start_ticks'] == owner.root['start_ticks'])
        if not nonce_ok and not known_root:
            return finish('foreign', 'NONCE_MISMATCH')
        accepted = owner.capture(row)
        result['capture_accepted'] = accepted
        again = proc_stat(pid)
        result['identity_after_capture'] = again
        if again['start_ticks'] != row['start_ticks']:
            return finish('foreign', 'PID_REUSED_DURING_OBSERVATION')
        if again['state'] == 'Z':
            return finish('unknown', 'PROCESS_ZOMBIE')
        nonce_after = _nonce_matches(pid, owner.nonce)
        result['nonce_matches_after_capture'] = nonce_after
        if not nonce_after and not known_root:
            return finish('foreign', 'NONCE_CHANGED_DURING_OBSERVATION')
        if not accepted:
            return finish('unknown', 'CAPTURE_REJECTED')
        return finish('own', 'LIVE_IDENTITY_VERIFIED')
    except (FileNotFoundError, ProcessLookupError):
        return finish('unknown', 'PROCESS_GONE')
    except (OSError, ValueError) as exc:
        result['error_type'] = type(exc).__name__
        return finish('unknown', 'IDENTITY_READ_FAILED')


def snapshot(owner=None, budget=8):
    began = time.monotonic()
    deadline = began + budget

    def query(kind=None, card=None):
        started = time.monotonic()
        started_utc = utc()

        def done(result):
            result.update(started_monotonic=started, started_utc=started_utc,
                          finished_monotonic=time.monotonic(), finished_utc=utc())
            return result

        remaining = deadline - started
        if remaining <= 0:
            return done(dict(ok=False, error='probe budget expired'))
        argv = ['npu-smi', 'info', '-l'] if kind is None else [
            'npu-smi', 'info', '-t', kind, '-i', str(card)]
        try:
            p = subprocess.run(argv, capture_output=True, text=True,
                               timeout=min(2, remaining))
            return done(dict(ok=p.returncode == 0, exit=p.returncode,
                             stdout=p.stdout, stderr=p.stderr[:300], argv=argv))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return done(dict(ok=False, error=type(exc).__name__, argv=argv))

    listing = query()
    cards = sorted({int(x) for x in re.findall(
        r'(?im)^\s*NPU\s+ID\s*:\s*(\d+)\s*$', listing.get('stdout', ''))})
    if not listing['ok'] or cards != list(range(16)):
        return dict(available=False, health_ok=False,
                    reason='enumeration_failed_or_layout_changed',
                    card_ids=cards, listing=listing, elapsed=time.monotonic()-began)

    def one(card):
        def memory_sample():
            memory = query('proc-mem', card)
            pids = process_pids(memory.get('stdout', ''))
            no_process = 'No process in device.' in memory.get('stdout', '')
            known = memory['ok'] and (no_process or bool(pids)) and not (no_process and pids)
            observations = [_pid_observation(owner, pid) for pid in pids] if known else []
            return dict(query=memory, pids=pids, no_process=no_process,
                        occupancy_known=bool(known), identities=observations)

        sample = memory_sample()
        observations = sample['identities']
        own = [x['pid'] for x in observations if x['classification'] == 'own']
        foreign = [x['pid'] for x in observations if x['classification'] == 'foreign']
        unknown = [x['pid'] for x in observations if x['classification'] == 'unknown']
        health = query('health', card)
        faults = query('current-fault-event', card)
        fields = re.findall(r'(?im)^\s*[^:\n]*(?:health|status)[^:\n]*:\s*([^\n]+)',
                            health.get('stdout', ''))
        healthy = health['ok'] and bool(fields) and all(
            re.fullmatch(r'OK|Normal|Healthy', value.strip(), re.I) for value in fields)
        count = re.search(r'Fault\s+Event\s+Count\s*:\s*(\d+)', faults.get('stdout', ''), re.I)
        fault_free = bool(faults['ok'] and count and int(count.group(1)) == 0)
        return dict(card=card,
                    healthy=bool(healthy),
                    fault_free=fault_free,
                    occupancy_known=bool(sample['occupancy_known']),
                    verified=bool(sample['occupancy_known'] and healthy and fault_free and not unknown),
                    own_pids=own, foreign_pids=foreign, identity_unverifiable_pids=unknown,
                    idle=bool(sample['occupancy_known'] and sample['no_process']),
                    identity_observations=observations,
                    memory_samples=[sample],
                    queries=dict(memory=sample['query'], health=health, faults=faults))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(one, cards))
    health_ok = all(r['healthy'] and r['fault_free'] and r['occupancy_known'] for r in rows)
    reason = ('health_or_probe_unverifiable' if not health_ok
              else 'foreign_device_process' if any(r['foreign_pids'] for r in rows)
              else 'device_process_identity_unverifiable' if any(r['identity_unverifiable_pids'] for r in rows)
              else 'verified')
    return dict(available=all(r['verified'] and not r['foreign_pids'] for r in rows),
                health_ok=health_ok,
                reason=reason,
                card_ids=cards, cards=rows, elapsed=time.monotonic()-began)


RUNTIME_CONTENTION_REASONS = ('foreign_device_process', 'device_process_identity_unverifiable')


class Guard:
    def __init__(self, config, stdin=sys.stdin, stdout=sys.stdout, probe=snapshot):
        if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
            raise RuntimeError('pidfd identity-safe cleanup is required')
        self.config, self.stdin, self.stdout, self.probe = config, stdin, stdout, probe
        self.commands = queue.Queue()
        self.abort = threading.Event()
        self.finished = threading.Event()
        self.last_heartbeat = time.monotonic()
        self.reason = None
        self.owner = None
        self.child = None
        self.cleanup_confirmed = None
        self.runtime_contended = False
        self.contention_sample_count = 0
        self.contention_events = []
        self.event_lock = threading.Lock()
        self.abort_lock = threading.Lock()
        self.root = Path(config['evidence_root'])
        self.root.mkdir(parents=True, exist_ok=False)
        self.event_file = self.root / 'guard-events.jsonl'
        self.process_log = None
        try:
            os.set_blocking(self.stdout.fileno(), False)
        except (AttributeError, OSError, ValueError):
            pass

    def event(self, kind, **fields):
        row = dict(event=kind, utc=utc(), monotonic=time.monotonic(), **fields)
        with self.event_lock:
            with self.event_file.open('a') as f:
                f.write(json.dumps(row) + '\n')
            wire = row
            if kind == 'snapshot':
                r = fields['result']
                wire = dict(event=kind, utc=row['utc'], monotonic=row['monotonic'],
                            available=r['available'], health_ok=r.get('health_ok'),
                            reason=r.get('reason'),
                            probe_elapsed=r.get('elapsed'),
                            foreign=[dict(card=c['card'], pids=c['foreign_pids'])
                                     for c in r.get('cards', []) if c.get('foreign_pids')],
                            unverified_cards=[c['card'] for c in r.get('cards', [])
                                              if not c.get('verified')])
            try:
                print(json.dumps(wire), file=self.stdout, flush=True)
            except (OSError, BlockingIOError):
                self.reason = self.reason or 'control_output_failed'
                self.abort.set()

    def stop(self, reason):
        with self.abort_lock:
            if not self.abort.is_set():
                self.reason = reason
                self.event('abort_requested', reason=reason)
                self.abort.set()

    def read_commands(self):
        try:
            for line in self.stdin:
                command = json.loads(line)
                if command.get('action') == 'heartbeat':
                    self.last_heartbeat = time.monotonic()
                elif command.get('action') == 'stop':
                    self.stop('coordinator_stop:' + str(command.get('reason', '')))
                else:
                    self.commands.put(command)
            self.stop('coordinator_stdin_closed')
        except Exception as e:
            self.stop('control_channel_error:' + type(e).__name__)

    def watchdog(self):
        while not self.finished.wait(.1):
            if time.monotonic() - self.last_heartbeat > self.config.get('heartbeat_timeout', 8):
                self.stop('coordinator_heartbeat_expired')
            if self.abort.is_set() and self.owner:
                self.cleanup_confirmed = self.owner.stop(self.config.get('term_grace', 3))
                self.event('cleanup_complete', confirmed=self.cleanup_confirmed)
                return

    def check(self):
        try:
            result = self.probe(self.owner, self.config.get('probe_budget', 8))
        except Exception as e:
            result = dict(available=False, health_ok=False, reason='probe_exception:' + type(e).__name__)
        self.event('snapshot', result=result)
        return result

    def _is_nonfatal_runtime_contention(self, check):
        return (
            bool(self.config.get('finish_on_runtime_foreign', False))
            and check.get('health_ok') is True
            and check.get('reason') in RUNTIME_CONTENTION_REASONS
        )

    def run(self):
        threading.Thread(target=self.read_commands, daemon=True).start()
        watchdog = threading.Thread(target=self.watchdog, daemon=True)
        watchdog.start()
        initial = self.check()
        if not initial['available']:
            self.event('unavailable_before_launch', result=initial)
            self.finished.set()
            result = dict(status='NOT_LAUNCHED_UNAVAILABLE', device_launch=False,
                          launcher_started=False, reason=initial.get('reason'),
                          samples_acceptable=False, exclusive_samples_acceptable=False,
                          runtime_contended=False, sample_quality='unlaunched')
            (self.root / 'guard-result.json').write_text(json.dumps(result, indent=2))
            self.event('finished', result=result)
            return result
        self.event('ready')
        armed = None
        last_wait_probe = time.monotonic()
        while not self.abort.is_set():
            if armed is None and time.monotonic() - last_wait_probe >= 5:
                waiting_check = self.check()
                last_wait_probe = time.monotonic()
                if not waiting_check['available']:
                    self.stop('waiting_idle_window_lost:' + waiting_check.get('reason', 'unknown'))
                    break
            try:
                command = self.commands.get(timeout=.1)
            except queue.Empty:
                continue
            if command.get('action') == 'arm':
                final = self.check()
                if not final['available']:
                    self.stop('final_prelaunch_check_failed')
                    break
                armed = time.monotonic()
                self.event('armed', probe_completed_monotonic=armed)
                continue
            if command.get('action') != 'launch':
                continue
            if armed is None or time.monotonic() - armed > 2:
                self.stop('stale_or_missing_cross_host_arm')
                break
            if self.abort.is_set():
                break
            ledger = Path(self.config.get('launch_ledger', self.root / 'launch-once.json'))
            with ledger.open('x') as f:
                json.dump(dict(nonce=self.config['nonce'], utc=utc(),
                               guard_root=str(self.root), argv=self.config['argv']), f)
            env = dict(os.environ, **self.config.get('environment', {}))
            env['DEEPEP_CANN93_EXPERIMENT'] = self.config['nonce']
            self.process_log = (self.root / 'launcher.log').open('wb')
            self.child = subprocess.Popen(self.config['argv'], cwd=self.config['cwd'],
                                          env=env, stdout=self.process_log,
                                          stderr=subprocess.STDOUT, start_new_session=True)
            self.owner = OwnedSession(self.child, self.config['nonce'], self.event)
            (self.root / 'owned-session.json').write_text(json.dumps(self.owner.root))
            self.event('started', root_identity=self.owner.root)
            break
        began = time.monotonic()
        while self.child and self.child.poll() is None and not self.abort.is_set():
            if time.monotonic() - began > self.config.get('launcher_timeout', 650):
                self.stop('launcher_timeout')
                break
            check = self.check()
            if not check['available']:
                if self._is_nonfatal_runtime_contention(check):
                    self.runtime_contended = True
                    self.contention_sample_count += 1
                    foreign_cards = [
                        dict(card=c['card'], pids=c.get('foreign_pids', []),
                             unknown_pids=c.get('identity_unverifiable_pids', []))
                        for c in check.get('cards', [])
                        if c.get('foreign_pids') or c.get('identity_unverifiable_pids')
                    ]
                    if len(self.contention_events) < 20:
                        self.contention_events.append(dict(
                            utc=utc(), reason=check.get('reason'), foreign=foreign_cards))
                    self.event('runtime_foreign_observed',
                               abort=False,
                               policy='finish_then_exit_contended',
                               reason=check.get('reason'),
                               sample_count=self.contention_sample_count,
                               foreign=foreign_cards)
                else:
                    self.stop(check['reason'])
                    break
            self.abort.wait(self.config.get('run_interval', 2))
        if self.abort.is_set() and self.owner:
            watchdog.join(timeout=self.config.get('term_grace', 3) + 7)
            if self.cleanup_confirmed is not True:
                self.event('cleanup_unconfirmed')
        elif self.owner:
            owned, unknown = self.owner.active()
            if owned or unknown:
                self.stop('launcher_exited_with_session_members')
                watchdog.join(timeout=self.config.get('term_grace', 3) + 7)
            else:
                self.cleanup_confirmed = True
        rc = self.child.poll() if self.child else None
        self.finished.set()
        if self.process_log:
            self.process_log.close()
        clean_finish = (
            self.child is not None
            and rc == 0
            and not self.abort.is_set()
            and self.cleanup_confirmed is True
        )
        status = (
            'INTERRUPTED_REJECT_SAMPLES' if self.abort.is_set()
            else ('EXITED_CONTENDED' if self.runtime_contended else 'EXITED') if self.child
            else 'NOT_LAUNCHED'
        )
        result = dict(
            status=status,
            launcher_started=self.child is not None,
            device_launch_confirmed_by_guard=False,
            exit_code=rc,
            reason=self.reason,
            cleanup_confirmed=self.cleanup_confirmed,
            runtime_contended=self.runtime_contended,
            contention_sample_count=self.contention_sample_count,
            contention_events_head=self.contention_events[:5],
            sample_quality='contended' if self.runtime_contended else 'exclusive',
            evidence_root=str(self.root),
            samples_acceptable=clean_finish,
            exclusive_samples_acceptable=bool(clean_finish and not self.runtime_contended),
        )
        (self.root / 'guard-result.json').write_text(json.dumps(result, indent=2))
        self.event('finished', result=result)
        return result


def main():
    config = json.loads(sys.stdin.readline())
    guard = None
    try:
        guard = Guard(config)
        guard.run()
    except Exception as e:
        if guard:
            guard.stop('guard_exception:' + type(e).__name__)
            if guard.owner:
                guard.cleanup_confirmed = guard.owner.stop(config.get('term_grace', 3))
            guard.finished.set()
            guard.event('guard_exception', error=type(e).__name__, message=str(e)[:300])
        raise


if __name__ == '__main__':
    main()
