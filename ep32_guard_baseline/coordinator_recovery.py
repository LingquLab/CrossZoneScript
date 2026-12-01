"""Green foreground controller: one distributed experiment, with fail-closed peers.

The caller supplies prevalidated exact argv/cwd/environment for each host.
No candidate selection, fixture generation, resource reset, or parser weakening
is performed here. Existing deployment credentials come from the retained PRE.
"""
import concurrent.futures
import contextlib
import datetime
import json
from pathlib import Path
import queue
import shlex
import subprocess
import threading
import time
import uuid


@contextlib.contextmanager
def experiment_lock(path):
    """OS-released lock shared by all cases in this green session."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if path.stat().st_size == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if __import__('os').name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


class Peer:
    def __init__(self, pre, host, agent_path, config, archive, inbox):
        self.host, self.config = host, config
        self.archive, self.inbox = archive, inbox
        self.stderr = (archive / (host + '.ssh.stderr')).open('wb')
        interpreter = config['agent_python']
        if not interpreter.startswith('/'):
            raise ValueError('Guard requires its explicitly verified absolute interpreter')
        self.process = subprocess.Popen(
            pre + ['root@' + host, shlex.quote(interpreter) + ' -u ' + shlex.quote(agent_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
            text=True, encoding='utf-8', bufsize=1)
        self.closed = False
        self.send(config)
        threading.Thread(target=self.read, daemon=True).start()

    def send(self, command):
        if self.closed:
            return False
        try:
            self.process.stdin.write(json.dumps(command) + '\n')
            self.process.stdin.flush()
            return True
        except (OSError, ValueError):
            self.closed = True
            return False

    def read(self):
        path = self.archive / (self.host + '.events.jsonl')
        try:
            with path.open('w', encoding='utf-8') as f:
                for line in self.process.stdout:
                    f.write(line)
                    f.flush()
                    try:
                        row = json.loads(line)
                    except ValueError:
                        self.inbox.put((self.host, dict(event='invalid_control_output')))
                        continue
                    self.inbox.put((self.host, row))
        finally:
            self.inbox.put((self.host, dict(event='control_eof')))

    def close_control(self):
        self.closed = True
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass


def admitted_to_launch(armed, hosts, now):
    return set(armed) == set(hosts) and all(now - armed[h] <= 1 for h in hosts)


def run_attempt(pre, hosts, agent_paths, configs, archive, timeout=700):
    archive.mkdir(parents=True, exist_ok=False)
    inbox = queue.Queue()
    peers = {}
    ready, armed, started, finished = set(), {}, set(), {}
    reason = None
    launched = False
    began = time.monotonic()
    heartbeat = 0
    arm_sent = False
    all_ready_since = None
    journal = archive / 'coordinator.jsonl'

    def event(kind, **fields):
        with journal.open('a') as f:
            f.write(json.dumps(dict(event=kind, monotonic=time.monotonic(),
                                    utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                    **fields)) + '\n')

    def stop_all(why):
        nonlocal reason
        reason = reason or why
        event('stop_all_owned_only', reason=reason)
        for p in peers.values():
            p.send(dict(action='stop', reason=reason))

    try:
        for host in hosts:
            peers[host] = Peer(pre, host, agent_paths[host], configs[host], archive, inbox)
        while len(finished) < len(hosts):
            now = time.monotonic()
            if (all_ready_since is not None and not arm_sent and reason is None
                    and now - all_ready_since >= 30):
                arm_sent = True
                event('stable_idle_window_admitted', duration_seconds=now-all_ready_since)
                for peer in peers.values():
                    peer.send(dict(action='arm'))
            if now - heartbeat >= 1:
                heartbeat = now
                for peer in peers.values():
                    if peer.host not in finished and not peer.send(dict(action='heartbeat')):
                        stop_all('control_write_failed:' + peer.host)
            if now - began > timeout:
                stop_all('distributed_attempt_timeout')
                break
            try:
                host, row = inbox.get(timeout=.1)
            except queue.Empty:
                continue
            event('peer_event', host=host, payload=row)
            kind = row.get('event')
            if kind == 'snapshot' and row.get('available') is False:
                # Ready is a revocable observation, never an occupancy reservation.
                ready.discard(host)
                armed.pop(host, None)
                all_ready_since = None
                stop_all(('runtime_resources_lost:' if started else 'prelaunch_resources_lost:') + host + ':' + str(row.get('reason','unknown')))
            elif kind == 'ready':
                ready.add(host)
                if ready == set(hosts) and all_ready_since is None and reason is None:
                    all_ready_since = time.monotonic()
                    event('stable_idle_window_started', required_seconds=30)
            elif kind == 'armed':
                if reason is not None or host not in ready or host in finished:
                    continue
                armed[host] = time.monotonic()
                if set(armed) == set(hosts) and not launched:
                    if admitted_to_launch(armed, hosts, time.monotonic()) and reason is None:
                        launched = True
                        event('all32_recently_admitted_launch_once', arm_receipt_times=armed)
                        for p in peers.values():
                            if not p.send(dict(action='launch')):
                                stop_all('launch_control_write_failed')
                    else:
                        # Do not release the early host while the peer's probe is
                        # stale. A fresh attempt can retry later without any NPU use.
                        stop_all('cross_host_probe_not_fresh_enough')
            elif kind == 'started':
                started.add(host)
            elif kind in ['abort_requested', 'guard_exception', 'invalid_control_output']:
                stop_all(kind + ':' + host + ':' + str(row.get('reason', row.get('message', ''))))
            elif kind == 'unavailable_before_launch':
                stop_all('resources_unavailable:' + host)
            elif kind == 'finished':
                finished[host] = row['result']
                if launched and not row['result'].get('samples_acceptable'):
                    stop_all('peer_failed_or_interrupted:' + host)
            elif kind == 'control_eof' and host not in finished:
                stop_all('control_eof_before_confirmed_cleanup:' + host)
                break
        if set(finished) == set(hosts):
            accepted = all(r.get('samples_acceptable') for r in finished.values())
            confirmed_no_start = not started and all(
                (r.get('launcher_started') is False or
                 (r.get('status') == 'NOT_LAUNCHED_UNAVAILABLE' and r.get('device_launch') is False))
                for r in finished.values())
            result = dict(status='PROCESS_EXECUTION_COMPLETE' if accepted else
                          'NOT_LAUNCHED_WAIT' if not launched or confirmed_no_start else 'INTERRUPTED_OR_FAILED',
                          process_execution_accepted=accepted,
                          launch_released=launched, started_hosts=sorted(started),
                          guard_confirmed_no_start=confirmed_no_start,
                          reason=reason, hosts=finished)
        else:
            result = dict(status='CLEANUP_CONFIRMATION_PENDING',
                          process_execution_accepted=False, launch_released=launched,
                          started_hosts=sorted(started), reason=reason, hosts=finished)
    except Exception as e:
        stop_all('coordinator_exception:' + type(e).__name__)
        result = dict(status='CLEANUP_CONFIRMATION_PENDING' if launched else 'NOT_LAUNCHED_ERROR',
                      process_execution_accepted=False, launch_released=launched,
                      started_hosts=sorted(started), reason=str(e)[:300], hosts=finished)
    finally:
        # EOF is a second independent stop signal; agents retain their local
        # heartbeat watchdog even if this Windows controller is interrupted.
        for p in peers.values():
            p.close_control()
        for p in peers.values():
            try:
                p.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                # Never kill an unknown server PID through an SSH shell.
                event('ssh_not_closed_cleanup_unconfirmed', host=p.host)
            p.stderr.close()
    (archive / 'attempt-result.json').write_text(json.dumps(result, indent=2))
    return result


def _wait_then_run_locked(pre, hosts, agent_paths, configs, archive, wait_seconds, verify_not_launched=None):
    deadline = time.monotonic() + wait_seconds
    while True:
        attempt = uuid.uuid4().hex[:10]
        # Attempt evidence directories differ, but launch_ledger stays fixed.
        current = {h: dict(c, evidence_root=c['evidence_root'] + '-' + attempt)
                   for h, c in configs.items()}
        result = run_attempt(pre, hosts, agent_paths, current, archive / attempt, timeout=min(700,max(1,deadline-time.monotonic())))
        if result['status'] != 'NOT_LAUNCHED_WAIT' or time.monotonic() >= deadline:
            return result
        # An unconsumed launch message is not proof of no effects. Retry only
        # after caller verifies both remote ledgers/events/cache/process evidence.
        if verify_not_launched is None or verify_not_launched(current, result) is not True:
            result['status']='NO_START_REQUIRES_LEDGER_AUDIT'
            result['reason']='No positive no-launch proof; no retry'
            return result
        with (archive / attempt / 'retry-proof-accepted.json').open('x') as f:
            json.dump(dict(no_launch_proved=True,launch_intent=result.get('launch_released'),started_hosts=result.get('started_hosts')),f)
        # No cards are held during this wait.
        time.sleep(min(30, max(0, deadline - time.monotonic())))


def wait_then_run(pre, hosts, agent_paths, configs, archive, lock_path, wait_seconds=1800, verify_not_launched=None):
    with experiment_lock(lock_path):
        return _wait_then_run_locked(pre, hosts, agent_paths, configs, archive, wait_seconds,verify_not_launched)
