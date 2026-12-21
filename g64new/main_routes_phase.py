"""Read-only device-counter help before serial OFF route scanning."""
from connection import *
import sys
command="/usr/local/Ascend/driver/tools/hccn_tool -h -g"
p=cloud(0,command,timeout=20)
(evidence/'hccn-get-help.out').write_bytes(p.stdout);(evidence/'hccn-get-help.err').write_bytes(p.stderr)
print(json.dumps(dict(hccn_get_help_exit=p.returncode,help_tail=p.stdout.decode(errors='replace')[-4500:],note='Read-only help only; no counter reset or traffic generated.')),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'build_mainroutes.py'),*sys.argv[1:]],check=True)
