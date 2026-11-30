"""Return the saved two-host orchestration status without replaying its operations."""
import json
from common import LOGS, report

report('moonep-pair-validation-recovery', {'read_only': True, 'workload_replayed': False,
    'saved': json.loads((LOGS / 'moonep-pair-validation.json').read_text())})
