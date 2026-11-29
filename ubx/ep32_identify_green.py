"""Identify the green workstation without opening SSH or reading credentials."""
import hashlib
import json
import pathlib
import socket


root = pathlib.Path.cwd().resolve()
identity = socket.gethostname() + '\n' + str(root)
receipt = root / 'ep32-188f69e36031-build.json'
data = json.loads(receipt.read_text()) if receipt.is_file() else {}
result = {
    'computer': socket.gethostname()[:64],
    'id': hashlib.sha256(identity.encode()).hexdigest()[:12],
    'old_traces': (root / 'artifacts/ep32-clock-full-6863d3b').is_dir(),
    'deploy_key': (pathlib.Path.home() / '.ssh/id_ed25519_deploy').is_file(),
    'build_passed': data.get('passed', False),
}
output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
assert len(output.encode()) <= 260
print(output)
