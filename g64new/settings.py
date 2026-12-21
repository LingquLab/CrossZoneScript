"""Offline configuration and identity checks; no network side effects."""
import argparse
import ipaddress
import json
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_CONFIG = Path(__file__).parent / 'jobs/a59d93d6/job.json'

def load_request():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    parser.add_argument('--job-config', type=Path)
    parsed = parser.parse_args()
    args = json.loads(parsed.args_file.read_text()) if parsed.args_file else {}
    config = args.get('job_config')
    if config is None:
        path = parsed.job_config or Path(args.get('job_config_path', DEFAULT_CONFIG))
        config = json.loads(path.read_text())
    validate_config(config)
    return args, config

def validate_config(config):
    assert str(uuid.UUID(config['job_id'])) == config['job_id'], 'invalid job ID'
    assert config['worker_count'] == config['declared_instance_count'] == 8
    assert len(config['workers']) == 8
    for i, worker in enumerate(config['workers']):
        assert worker['index'] == i and worker['name'] == 'worker-' + str(i)
        ipaddress.ip_address(worker['ip'])
    assert len({w['ip'] for w in config['workers']}) == 8
    assert re.fullmatch(r'[A-Za-z0-9_.-]+', config['key_pair'])
    if config.get('entry') is not None:
        entry_parts(config)

def entry_parts(config):
    entry = config.get('entry')
    assert entry, 'new entry not supplied; network operations disabled'
    if isinstance(entry, str):
        value = urlsplit(entry)
        assert value.scheme == 'ssh' and not value.password and not value.query and not value.fragment
        host, user, port = value.hostname, value.username, value.port
    else:
        host, user, port = entry['host'], entry['user'], entry['port']
    assert re.fullmatch(r'[A-Za-z0-9.-]+', host or '')
    assert re.fullmatch(r'[A-Za-z0-9_-]+', user or '')
    assert isinstance(port, int) and 0 < port < 65536
    return host, user, port

def gateway_command(config, initial=False):
    host, user, port = entry_parts(config)
    return ['ssh', '-i', str(Path.home() / 'Downloads' / (config['key_pair'] + '.pem')),
            '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=' + ('accept-new' if initial else 'yes'),
            '-o', 'ConnectTimeout=15', '-p', str(port), user + '@' + host]

def evidence_dir(config):
    return Path.cwd() / 'g64-jobs' / config['job_id'] / 'evidence'

def validate_discovery(config, info):
    assert info['ma_job_name'] == 'ma-job-' + config['job_id'], 'job identity mismatch'
    assert info['all_ok'] and info['worker_count'] == info['queried_count'] == 8
    assert len(info['workers']) == 8
    for expected, actual in zip(config['workers'], info['workers']):
        assert actual['name'] == expected['name'] and actual['ip'] == expected['ip']
        assert actual['ok'] and actual['npu_count'] == 8
        assert actual['ssh_target'] == expected['ip'], 'unverified endpoint alias'
        assert isinstance(actual['ssh_port'], int) and 0 < actual['ssh_port'] < 65536
        assert re.fullmatch(r'[A-Za-z0-9_.-]+', actual['hostname'])
    assert len({w['hostname'] for w in info['workers']}) == 8
    assert len({(w['ssh_target'], w['ssh_port']) for w in info['workers']}) == 8
