"""Classify the saved host64 probe failure without repeating remote work."""
import json
from pathlib import Path

evidence = json.loads(Path('npu79-64-occupancy-20261207.json').read_text(encoding='utf-8'))
host = next(row for row in evidence['hosts'] if row['host'] == '90.90.93.64')
error = host.get('stderr', '').lower()
reason = host.get('error', 'unclassified')
for marker, label in (
    ('permission denied', 'ssh_authentication_failed'),
    ('host key verification failed', 'ssh_host_key_verification_failed'),
    ('remote host identification has changed', 'ssh_host_key_changed'),
    ('connection refused', 'ssh_connection_refused'),
    ('timed out', 'ssh_connection_timeout'),
    ('no route to host', 'ssh_no_route_to_host'),
    ('could not resolve', 'ssh_name_resolution_failed'),
    ('python3: command not found', 'remote_python3_missing'),
    ('syntaxerror', 'remote_python_syntax_error'),
):
    if marker in error:
        reason = label
        break
print(json.dumps({'host': host['host'], 'ssh_exit': host.get('ssh_exit'),
                  'reason': reason, 'device_rows': len(host['devices'])}, separators=(',', ':')))
