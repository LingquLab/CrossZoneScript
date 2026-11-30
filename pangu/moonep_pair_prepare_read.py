"""Read saved two-host preparation errors without replaying preparation or device work."""
import json
from common import LOGS, report

latest = LOGS / 'moonep-pair-latest-id.txt'
report('moonep-pair-prepare-recovery', {'read_only': True,
    'launch_id': latest.read_text().strip() if latest.exists() else None,
    'logs': [{'file': path.name, 'bytes': path.stat().st_size,
              'tail': path.read_text(encoding='utf-8', errors='replace').splitlines()[-22:]}
             for alias in ('ma-0', 'ma-1') for extension in ('stdout', 'stderr')
             for path in [LOGS / (alias + '-remote_moonep_pair_prepare.' + extension)]
             if path.exists()], 'workload_replayed': False})
