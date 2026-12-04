"""Recover the exact build result, then prepare and run the first original capture."""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'route_allgather')]
from prepare import HOSTS,connect,execute
SHA='81e785dc30f1785fbf936c9af59ed19940a636f3'
STATE=Path('evidence/metadata-packed')/SHA


def recover_build():
    path=STATE/'build.json'
    if path.exists():return json.loads(path.read_text())
    # Read the immutable candidate artifact only; never replay the build.
    source="""import json
from pathlib import Path
root=Path('/mnt/share/ep64-flash-region-x/artifacts-metadata-packed/81e785dc30f1785fbf936c9af59ed19940a636f3/crlf-preserved')
result=root/'build-result.json'
value={'ok':False,'read_only':True,'build_root_exists':root.exists(),'result_exists':result.exists()}
if result.exists():
    value=json.loads(result.read_text())
    assert value['ok'] and value['candidate_commit']=='81e785dc30f1785fbf936c9af59ed19940a636f3'
else:
    value['compile_errors']=[line[:500] for path in root.glob('offline-low0-timer1/compile.log') for line in path.read_text(errors='replace').splitlines() if 'error:' in line][:12]
print(json.dumps(value))
"""
    client=None
    for attempt in range(5):
        try:client=connect(HOSTS[2]);break
        except Exception as error:
            if type(error).__name__!='AuthenticationException' or attempt==4:raise
            time.sleep(min(2**attempt,8))
    try:
        command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python -I -c '+shlex.quote(source)
        value=execute(client,command,timeout=60)
    finally:client.close()
    if value.get('ok'):
        STATE.mkdir(parents=True,exist_ok=True)
        (STATE/'build-recovered-read-only.json').write_text(json.dumps(value,indent=2))
        path.write_text(json.dumps(value,indent=2))
    return value


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text());assert options=={'action':'continue'}
    result=recover_build()
    if not result.get('ok'):
        print(json.dumps(dict(build=result,npu_work_started=False,continuation='Await or diagnose the existing build; no replay')))
        return
    import run_plan
    prepared=run_plan.main(dict(action='prepare'))
    baseline=run_plan.main(dict(action='blocks',blocks=[0]))
    print(json.dumps(dict(build=result,preparation=prepared,baseline=baseline)))


if __name__=='__main__':main()
