"""Check root SSH authentication to host188 once; no NPU, build, cleanup or test."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.188'}
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result={'host':args['host'],'read_only':True,'device_run':False,'probe_completed':True,'connected':False}
    try:
        probe=remote(args['host'],['id','-u'],timeout=35)
        Path('ssh188-connection-check.green.log').write_bytes(probe.stdout+probe.stderr)
        result['ssh_exit_code']=probe.returncode
        result['connected']=probe.returncode==0 and probe.stdout.strip()==b'0'
        if not result['connected']:
            error=probe.stderr.decode('utf-8',errors='replace').lower()
            result['reason']=next((reason for text,reason in (
                ('permission denied','authentication_failed'),('connection refused','connection_refused'),
                ('connection timed out','connection_timeout'),('no route to host','no_route'),
                ('host key verification failed','host_key_verification_failed'),
                ('could not resolve','name_resolution_failed'),('connection reset','connection_reset'),
                ('connection closed','connection_closed')) if text in error),'unclassified; saved locally')
    except subprocess.TimeoutExpired:
        result['reason']='probe_timeout'
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
