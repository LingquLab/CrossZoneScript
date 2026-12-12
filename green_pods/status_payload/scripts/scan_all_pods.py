"""Run the official 128-device checker and append Pod/whole-host selection summaries."""
import json
from pathlib import Path
import subprocess
import sys


def summarize(status,config):
    by_name={h['name']:h for h in config['environments']}
    pods={name:dict(hosts=0,idle=0,busy=0,unknown=0,idle_hosts=[]) for name in ('Pod-A','Pod-B','Pod-C')}
    idle=[]
    for env in status['environments']:
        host=by_name[env['name']];pod=host['name'].rsplit('-',1)[0];row=pods[pod];row['hosts']+=1
        for device in env['devices']:row[device['state']]+=1
        if env['status']=='idle':row['idle_hosts'].append(host['host']);idle.append(host['host'])
    status.update(pod_summary=pods,idle_whole_hosts=idle,idle_whole_host_count=len(idle),
                  enough_whole_hosts_for_64p=len(idle)>=8,resources_reserved=False,
                  selection_note='Availability snapshot only; check current devices, resource locks, environment and topology before launch.')
    return status


def main():
    root=Path(__file__).resolve().parent.parent
    config=root/'all-pods-env-list.json'
    command=[sys.executable,str(root/'scripts/check_npu_status.py'),str(config),'--max-workers','16',*sys.argv[1:]]
    p=subprocess.run(command,capture_output=True,text=True)
    if not p.stdout.strip():
        sys.stderr.write(p.stderr);return p.returncode or 3
    status=json.loads(p.stdout)
    print(json.dumps(summarize(status,json.loads(config.read_text())),indent=2))
    if p.stderr:sys.stderr.write(p.stderr)
    return p.returncode


if __name__=='__main__':raise SystemExit(main())
