"""Request that this run's own container supervisor stop its process group."""
import json,sys
from pathlib import Path
run_id=sys.argv[1]
assert all(c.isalnum() or c in '-_' for c in run_id)
reason=json.loads(sys.stdin.read());root=Path(__file__).parent/'results'/run_id
assert root.is_dir()
(root/'abort-request.json').write_text(json.dumps(reason,indent=2))
