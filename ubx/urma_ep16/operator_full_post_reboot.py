"""Check the confirmed boot and NIC recovery, then run one pinned full measurement.

This entry never reboots. A failed check or measurement is retained and not replayed.
"""
import argparse
import json
from pathlib import Path
import re
import runpy
from operator_full_run import remote

READY = r'''import json,pathlib,socket,sys,time
assert socket.gethostname()=='root-184'
expected=sys.argv[1];route=pathlib.Path(sys.argv[2]);deadline=time.monotonic()+120
assert pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()==expected
assert route.is_file() and isinstance(json.loads(route.read_text()),dict)
while True:
 ports={name:(pathlib.Path('/sys/class/infiniband')/name/'ports/1/state') for name in ('hrn5_'+str(i) for i in range(8))}
 states={name:p.read_text().strip() if p.is_file() else None for name,p in ports.items()}
 ready=all(value and value.startswith('4:') for value in states.values())
 if ready or time.monotonic()>=deadline:break
 time.sleep(5)
print(json.dumps({'post_reboot_ready':ready,'boot_id':expected,'nic_states':states,
 'uptime_seconds':float(pathlib.Path('/proc/uptime').read_text().split()[0])}))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['host']=='root@90.90.93.184' and re.fullmatch('[0-9a-f-]{36}',args['expected_boot_id'])
 result=remote(args['host'],['python3','-',args['expected_boot_id'],args['rootinfo']],READY.encode(),timeout=150)
 Path('operator-full-post-reboot-ready.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'post-reboot prerequisite read failed; local evidence retained'
 ready=json.loads(result.stdout);print(json.dumps(ready),flush=True)
 assert ready['post_reboot_ready'],'NIC recovery incomplete; test not launched'
 runpy.run_path(str(Path(__file__).with_name('operator_full_build_measure.py')),run_name='__main__')

if __name__=='__main__':main()
