"""Return the saved two-host orchestration status without replaying its operations."""
import json
from common import LOGS, report

saved = json.loads((LOGS / 'moonep-pair-validation.json').read_text())
result = {'read_only': True, 'workload_replayed': False, 'saved': saved}
if saved['status'] == 'PREPARING':
    logs = []
    for alias in saved.get('aliases', []):
        assert alias in ('ma-0', 'ma-1', 'ma-2')
        for extension in ('stdout', 'stderr'):
            path = LOGS / (alias + '-remote_moonep_pair_prepare.' + extension)
            if path.is_file():
                logs.append({'file': path.name, 'bytes': path.stat().st_size,
                    'tail': [line[:800] for line in path.read_text(encoding='utf-8', errors='replace').splitlines()[-16:]]})
    result['preparation_logs'] = logs
report('moonep-pair-validation-recovery', result)
