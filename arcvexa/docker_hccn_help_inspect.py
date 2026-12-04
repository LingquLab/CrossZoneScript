"""只读查看当前hccn_tool帮助以核实GET语法，并检查0/1卡占用，不运行测试。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import json,re,shutil,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
tool=shutil.which('hccn_tool')
if not tool:
    tool=next((str(path) for path in (Path('/usr/local/Ascend/driver/tools/hccn_tool'),Path('/usr/local/Ascend/driver/bin/hccn_tool')) if path.is_file()),None)
assert tool
p=subprocess.run([tool,'-h'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
assert len(p.stdout)+len(p.stderr)<=131072
lines=(p.stdout+p.stderr).decode(errors='replace').splitlines()
selected=set(range(min(22,len(lines))))
for i,line in enumerate(lines):
    if re.search(r'(?i)(ipaddr|ipaddress|IP address|\bGET\b|\busage\b|\-ip\b|\-g\b|device|卡)',line):
        selected.update(range(max(0,i-1),min(len(lines),i+3)))
help_lines=[re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',lines[i])[:300] for i in sorted(selected)[:80]]
inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),environments=[dict(name='hccn-help-local',ssh='local')])
checker=root/'.arcvexa/packages/docker'/runtime[:12]/'unpacked/check_npu_status.py'
p=subprocess.run(['/usr/bin/python3.11',str(checker),'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
assert p.returncode in (0,1,3)
occupancy=json.loads(p.stdout)
devices=[dict(id=item['id'],state=item['state']) for item in occupancy['environments'][0]['devices']]
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,hccn_tool=str(Path(tool).resolve()),
    help_excerpt=help_lines,help_total_lines=len(lines),current_occupancy=devices,safe_to_use=occupancy['safe_to_use']),ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-hccn-help')
