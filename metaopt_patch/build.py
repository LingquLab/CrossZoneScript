"""One saved, bounded header-only build on the authorized peer."""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'route_allgather'))
from prepare import connect,execute,HOSTS

if __name__=='__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text())
    assert options['action']=='build_crlf_verified'
    state=Path('evidence/metaopt-patch');state.mkdir(parents=True,exist_ok=True)
    request=json.loads((HERE/'candidate.json').read_text())
    prior=json.loads((state/'build.json').read_text())
    assert prior.get('ok') is False and prior.get('detail')=='deep_gemm/include/deep_gemm/comm/mega_moe.hpp'
    assert not (state/'build-crlf.started.json').exists(),'Read saved build effects; do not replay'
    (state/'build-crlf.started.json').write_text(json.dumps(request))
    source=(HERE/'remote_build.py').read_text();compile(source,'metaopt_remote_build.py','exec')
    shell='source /usr/local/Ascend/cann/set_env.sh\n/usr/local/python3.12.13/bin/python -I -c '+shlex.quote(source)
    client=connect(HOSTS[2])
    try:
        result=execute(client,'docker exec -i deepep_test bash -lc '+shlex.quote(shell),json.dumps(request).encode(),timeout=1350)
    finally:
        client.close()
    result=dict(host=HOSTS[2],**result)
    (state/'build-crlf.json').write_text(json.dumps(result,indent=2))
    assert result.get('ok'),'Inspect saved build result and logs; do not replay'
    print(json.dumps(result))
