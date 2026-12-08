"""有界复核偶发SSH认证，并仅恢复常驻shell/sleep测试容器；不启动NPU程序。"""
import argparse
import json
from pathlib import Path
import time

from pod_transport import PodTransport


REMOTE = r'''
import json,subprocess
name='deepep_test_zzy'
p=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=15)
assert p.returncode==0
data=json.loads(p.stdout)[0]
argv=tuple((data['Config'].get('Entrypoint') or [])+(data['Config'].get('Cmd') or []))
safe=argv in {('/bin/bash',),('bash',),('/bin/sh',),('sh',),('sleep','infinity'),
 ('/bin/bash','-c','sleep infinity'),('/bin/sh','-c','sleep infinity')}
before=data['State']['Running'];started=False
if not before and safe:
 p=subprocess.run(['docker','start',name],capture_output=True,text=True,timeout=20)
 started=p.returncode==0
p=subprocess.run(['docker','inspect','--format','{{.State.Running}}',name],capture_output=True,text=True,timeout=15)
running=p.returncode==0 and p.stdout.strip()=='true'
print(json.dumps({'node':2,'container':name,'running_before':before,'safe_idle_command':safe,
 'start_requested':not before and safe,'start_succeeded':started,'running':running,'npu_test_run':False}))
'''


def main(args):
    work=Path.cwd()/'dispatch-prepare-connections'
    transport=PodTransport(args,work)
    report={'scope':'bounded read-only SSH attempts and idle-container preparation; no NPU workload','authentication_attempts':[]}
    for attempt in range(2):
        row=transport.call(6,"import json\nprint(json.dumps({'node':6,'status':'CONNECTED','npu_test_run':False}))\n",40,'auth-attempt'+str(attempt+1))
        report['authentication_attempts'].append(row)
        if row.get('status')=='CONNECTED':break
        if attempt==0:time.sleep(5)
    report['container']=transport.call(2,REMOTE,60,'idle-container')
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
