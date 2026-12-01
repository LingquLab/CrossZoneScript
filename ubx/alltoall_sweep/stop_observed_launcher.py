"""Stop only the observed training launcher and its job shell before authorized NPU cleanup."""
import json
import os
from pathlib import Path
import signal
import sys
import time

# These identities came from the preceding read-only occupant process-tree capture.
expected=[(2509262,'36826198','pt_elastic'),(2509257,'36826198','bash')]
result=[]
for pid,starttime,comm in expected:
    base=Path('/proc')/str(pid)
    try:
        fields=(base/'stat').read_text().rpartition(')')[2].split()
        actual=(base/'comm').read_text().strip()
        if fields[19]!=starttime or actual!=comm:
            result.append({'pid':pid,'action':'identity_changed_not_signaled'})
            continue
        os.kill(pid,signal.SIGTERM)
        result.append({'pid':pid,'action':'sigterm','comm':comm})
    except (FileNotFoundError,ProcessLookupError):
        result.append({'pid':pid,'action':'already_exited'})
time.sleep(2)
path=Path(sys.argv[1])/('launcher-cleanup-'+str(time.time_ns())+'.json')
path.write_text(json.dumps(result,indent=2))
print(json.dumps({'launcher_cleanup':result}))
