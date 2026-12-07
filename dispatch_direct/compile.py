"""Start one bounded compile task with a pinned bundle; preserve failures for inspection."""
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
from prepare import HOSTS,connect,execute


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text())=={'action':'compile'}
    request=json.loads((HERE/'request.json').read_text())
    state=Path('evidence/dispatch-direct')/request['candidate_commit'];state.mkdir(parents=True,exist_ok=True)
    assert not (state/'compile.started.json').exists(),'Inspect saved effects; do not replay compile'
    source=(HERE/'remote_compile.py').read_text();compile(source,'dispatch_direct_remote_compile.py','exec')
    bundle=(HERE/'source-bundle.tar.gz').read_bytes();assert hashlib.sha256(bundle).hexdigest()==request['bundle_sha256']
    client=None
    for attempt in range(5):
        try:client=connect(HOSTS[2]);break
        except Exception as error:
            if type(error).__name__!='AuthenticationException' or attempt==4:raise
            time.sleep(min(2**attempt,8))
    try:
        (state/'compile.started.json').write_text(json.dumps(request))
        shell='/usr/local/python3.12.13/bin/python -I -c '+shlex.quote(source)+' '+shlex.quote(json.dumps(request))
        result=execute(client,'docker exec -i deepep_test '+shell,bundle,timeout=1650)
    finally:client.close()
    (state/'compile-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result));sys.exit(0 if result.get('ok') else 1)


if __name__=='__main__':main()
