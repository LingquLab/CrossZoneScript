"""Replay the pinned historical BS4 smoke on public_fp8 and public_fp8_1."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import sys

from source_bundle import prepare

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'fp8_ep16'))
from run import Controller, SSH, execute, sha

REVISION = '57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1'
BRANCH = 'codex/combine-ht-multi-jetty'
PAIR = ('public_fp8', 'public_fp8_1')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    args = args.get('args', args)
    root = Path.cwd() / 'fp8-ep16-20261201-205335'
    original = json.loads((root / 'state.json').read_text(encoding='utf-8'))
    alternate = root / 'alternate-fp8-2'
    if any(alternate.glob('*.claimed.json')):
        raise RuntimeError('alternate task has a prior launch claim requiring inspection')
    address = original['bootstrap'].rsplit(':', 1)[0]
    directory = root / 'historical-bs4'
    directory.mkdir()
    controller = Controller(directory, {'wait_seconds': args.get('wait_seconds', 86400)})
    controller.remote = original['remote']
    controller.state.update(revision=REVISION, pair=list(PAIR), remote=controller.remote,
                            config='EP16 BS4 H128 BF16 TopK4 single chunk, 16:16 shared QP, 32 AIV')
    controller.save()

    def remote_dir(host):
        return controller.remote_for(host) + '/historical-bs4'

    def query(host, action, *params, timeout=90):
        script = remote_dir(host) + '/remote.py'
        command = shlex.join(['python3', script, action, *map(str, params)])
        output = execute(SSH + [host, command], controller.log(host + '-' + action), timeout)
        summaries = [line for line in output.splitlines() if line.startswith('{') and line.endswith('}')]
        if len(summaries) != 1:
            raise RuntimeError('missing or ambiguous ' + action + ' response for ' + host)
        return json.loads(summaries[0])

    bundle, source = prepare(HERE / 'ep16_remote.py', directory, revision=REVISION, branch=BRANCH)
    if bundle is None:
        controller.state.update(status='STOPPED', source=source)
        controller.save()
        print(json.dumps({'status': 'SOURCE_FAILED', 'source': source}))
        return
    archive = directory / 'historical-source.tar.gz'
    archive.write_bytes(bundle)

    def build(host):
        path = remote_dir(host)
        execute(SSH + [host, 'umask 077 && mkdir ' + shlex.quote(path)], controller.log(host + '-mkdir'), 30)
        remote_archive = path + '/' + archive.name
        controller.scp_to(host, archive, remote_archive)
        checksum = execute(SSH + [host, shlex.join(['sha256sum', remote_archive])],
                           controller.log(host + '-sha256'), 60)
        if sha(archive) not in {line.split()[0] for line in checksum.splitlines() if line.split()}:
            raise RuntimeError('source archive checksum mismatch on ' + host)
        execute(SSH + [host, shlex.join(['tar', '-xzf', remote_archive, '-C', path])],
                controller.log(host + '-unpack'), 80)
        steps = {}
        for action, stages, timeout in [('build', ('built',), 500),
                                        ('rebuild_fixture', ('fixture_built',), 155),
                                        ('stage_object', ('object_staged', 'already_staged'), 60)]:
            result = query(host, action, path, timeout=timeout)
            steps[action] = result
            if result.get('stage') not in stages:
                return dict(ready=False, steps=steps)
        return dict(ready=True, steps=steps)

    with ThreadPoolExecutor(max_workers=2) as pool:
        builds = dict(zip(PAIR, pool.map(build, PAIR)))
    controller.state['builds'] = builds
    if any(not result['ready'] for result in builds.values()):
        controller.state['status'] = 'STOPPED'
        controller.save()
        print(json.dumps({'status': 'BUILD_FAILED', 'builds': builds}))
        return
    controller.state['status'] = 'WAITING_FOR_PAIR'
    controller.save()
    controller.wait_idle(list(PAIR), controller.wait_budget)

    port = query(PAIR[0], 'port', address, timeout=35)['port']
    endpoint = f'{address}:{port}'
    controller.state.update(status='RUNNING', endpoint=endpoint)
    controller.save()

    # Hold the same per-host device lock used by the other session runners.
    guard = '''import fcntl, json, pathlib, subprocess, sys
base, path, node, endpoint = sys.argv[1:]
sys.path.insert(0, base)
from worker import occupancy
with (pathlib.Path(base) / 'ep16-device.lock').open('a+') as lock:
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = occupancy()
    if not state['all_idle']:
        print(json.dumps({'status': 'NOT_STARTED_BUSY', **state}))
    else:
        subprocess.run(['python3', path + '/remote.py', 'launch', path, node, endpoint, 'repro-bs4'],
                       check=True, timeout=120)
'''

    def launch(item):
        node, host = item
        command = shlex.join(['python3', '-c', guard, controller.remote_for(host), remote_dir(host), str(node), endpoint])
        output = execute(SSH + [host, command], controller.log(host + '-launch'), 135)
        return json.loads(next(line for line in reversed(output.splitlines()) if line.startswith('{')))

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = dict(zip(PAIR, pool.map(launch, enumerate(PAIR))))
    ranks = [rank for result in runs.values() for rank in result.get('ranks', [])]
    passed = sum(rank.get('exit') == 0 and rank.get('passed') is True for rank in ranks)
    complete = sorted(rank['rank'] for rank in ranks) == list(range(16))
    status = 'PASS' if complete and passed == 16 else 'FAILED' if complete else 'INCOMPLETE'
    controller.state.update(status=status, runs=runs, rank_pass=passed)
    controller.save()
    print(json.dumps(dict(status=status, revision=REVISION, pair=PAIR, rank_pass=passed, builds=builds, runs=runs)))


if __name__ == '__main__':
    main()
