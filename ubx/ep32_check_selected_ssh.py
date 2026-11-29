"""Check the selected original computer's existing SSH connections only."""
import json
import subprocess

from ssh_login import green_id, is_selected_green, ssh_options


result = {'selected': is_selected_green()}
if result['selected']:
    result['id'] = green_id()
    hosts = []
    for host in ('90.90.93.86', '90.90.93.83'):
        completed = subprocess.run(
            ['ssh', *ssh_options(), 'root@' + host, 'hostname'],
            capture_output=True, text=True, timeout=15)
        entry = {'host': host, 'exit': completed.returncode}
        if completed.returncode == 0:
            entry['name'] = completed.stdout.strip()[:32]
        else:
            entry['error'] = completed.stderr.strip().splitlines()[-1][-100:] if completed.stderr.strip() else 'No diagnostic'
        hosts.append(entry)
    result['hosts'] = hosts
output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
assert len(output.encode()) <= 400
print(output)
if result['selected'] and any(host['exit'] for host in result['hosts']):
    raise SystemExit(1)
