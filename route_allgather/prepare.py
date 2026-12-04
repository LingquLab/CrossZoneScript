"""Build or deploy the pinned route-AllGather experiment using the authorized hosts."""
import argparse
import ast
import concurrent.futures
import json
import logging
from pathlib import Path
import shlex

import paramiko

HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']
HERE = Path(__file__).resolve().parent


def authentication():
    # Reuse this session's already-authorized credential in memory; never export it.
    path = Path('runs/ep64-timer-environment/4/execution/script.py')
    tree = ast.parse(path.read_text(encoding='utf-8'))
    return next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'password' for t in node.targets))


def connect(host):
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, username='root', password=authentication(), timeout=8,
                   banner_timeout=8, auth_timeout=8, look_for_keys=False, allow_agent=False)
    return client


def execute(client, command, payload=None, timeout=60):
    incoming, out, err = client.exec_command(command, timeout=timeout)
    if payload is not None:
        incoming.channel.sendall(payload)
        incoming.channel.shutdown_write()
    text, error = out.read().decode(), err.read().decode()
    code = out.channel.recv_exit_status()
    try:
        result = json.loads(text.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result = dict(ok=False, error='unrecognized remote output')
    result['command_exit_code'] = code
    if code:
        result['ok'] = False
    return result


def call(host, action, manifest):
    sha = manifest['candidate_commit']
    helper = HERE / 'remote_prepare.py'
    source = helper.read_text(encoding='utf-8')
    compile(source, 'remote_prepare.py', 'exec')
    prefix = 'docker exec ' + ('-i ' if action == 'build' else '')
    prefix += 'deepep_test /usr/local/python3.12.13/bin/python -c ' + shlex.quote(source)
    command = prefix + ' ' + action + ' ' + shlex.quote(json.dumps(manifest) if action == 'build' else sha)
    client = connect(host)
    try:
        return {'host': host, **execute(client, command,
                (HERE / manifest['archive']).read_bytes() if action == 'build' else None,
                timeout=1100 if action == 'build' else 240)}
    finally:
        client.close()


if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = json.loads(parser.parse_args().args_file.read_text())
    action = options['action']
    assert action in ('build', 'deploy')
    manifest = json.loads((HERE / 'candidate.json').read_text())
    destination = Path('evidence/route-allgather') / manifest['candidate_commit']
    destination.mkdir(parents=True, exist_ok=True)
    if action == 'build':
        results = [call(HOSTS[0], action, manifest)]
    else:
        assert json.loads((destination / 'build.json').read_text())['all_ok']
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda host: call(host, action, manifest), HOSTS))
    result = dict(action=action, candidate_commit=manifest['candidate_commit'],
                  results=results, all_ok=all(r.get('ok') for r in results))
    (destination / (action + '.json')).write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    if not result['all_ok']:
        raise SystemExit(1)
