"""Read current SSH alias ports and check the three explicitly requested eight-device hosts once."""
import json
import shutil
from common import ALIASES, LOGS, report, run
from occupancy_checker import check_targets, load_config

environments = []
for alias in ALIASES:
    settings = run([shutil.which('ssh'), '-G', alias], 'occupancy-ssh-' + alias, timeout=15)
    effective = dict(line.split(' ', 1) for line in settings.splitlines() if ' ' in line)
    environments.append({'name': alias, 'host': alias, 'user': effective['user'],
                         'port': int(effective['port'])})
inventory = {'version': 1, 'defaults': {'devices': list(range(8)),
             'connect_timeout_seconds': 10, 'probe_timeout_seconds': 20},
             'environments': environments}
path = LOGS / 'occupancy-env-list.json'
path.write_text(json.dumps(inventory, indent=2), encoding='utf-8')
result = check_targets(load_config(str(path)), max_workers=3)
assert len(result['environments']) == 3 and result['summary']['devices'] == 24
report('moonep-current-occupancy', {'read_only': True, 'workload_launched': False, **result})
