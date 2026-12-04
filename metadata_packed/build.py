"""Build the pinned ordinary-mode timer-on candidate once; no NPU execution."""
import argparse
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'route_allgather'))
from prepare import connect,execute,HOSTS


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text());assert options=={'action':'build'}
    request=json.loads((HERE/'candidate.json').read_text())
    state=Path('evidence/metadata-packed')/request['candidate_commit'];state.mkdir(parents=True,exist_ok=True)
    assert not (state/'build.started.json').exists(),'Inspect saved build effects; never replay'
    source=(HERE/'remote_build.py').read_text();compile(source,'packed_remote_build.py','exec')
    client=None
    for attempt in range(5):
        try:
            client=connect(HOSTS[2]);break
        except Exception as error:
            if type(error).__name__!='AuthenticationException' or attempt==4:raise
            time.sleep(min(2**attempt,8))
    assert client is not None
    try:
        (state/'build.started.json').write_text(json.dumps(dict(candidate_commit=request['candidate_commit'],source_sha256=hashlib.sha256(source.encode()).hexdigest())))
        shell='source /usr/local/Ascend/cann/set_env.sh\n/usr/local/python3.12.13/bin/python -I -c '+shlex.quote(source)
        result=execute(client,'docker exec -i deepep_test bash -lc '+shlex.quote(shell),json.dumps(request).encode(),timeout=600)
    finally:client.close()
    result=dict(host=HOSTS[2],**result)
    (state/'build.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    if not result.get('ok'):sys.exit(1)


if __name__=='__main__':main()
