"""只读核对63的MC2成功后占用：本轮容器PID、30秒有界复查及当前进程归属，不终止进程。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import datetime,json,re,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'rdma-enumerate63-probe.json').read_text())
assert receipt['npu_smoke_passed'] and receipt['owned_container_stopped'] and receipt['occupancy_after_failed']
assert all(item['status']=='passed' and item['cleanup']=='completed' for item in receipt['rank_statuses'])
p=subprocess.run(['docker','container','inspect',receipt['container']],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
assert p.returncode==0
container=json.loads(p.stdout)[0]
assert container['State']['Status']=='exited' and container['State']['Pid']==0
inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),environments=[dict(name='mc2-post-local',ssh='local')])
checker=root/'.arcvexa/packages/docker'/runtime[:12]/'unpacked/check_npu_status.py'
p=subprocess.run(['/usr/bin/python3.11',str(checker),'-','--wait-timeout','30','--interval','5'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=90)
assert p.returncode in (0,1,3)
report=json.loads(p.stdout)
occupancy=[dict(id=item['id'],state=item['state']) for item in report['environments'][0]['devices']]
details=[]
for device in (0,1):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
    assert len(p.stdout)<=65536
    text=p.stdout.decode(errors='replace')
    pids=sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',text)})
    processes=[]
    for pid in pids[:16]:
        folder=Path('/proc')/str(pid)
        item=dict(pid=pid,host_process_present=folder.exists(),belongs_to_test_container=None)
        if (folder/'cgroup').is_file():
            try:
                cgroup=(folder/'cgroup').read_text()
                item['belongs_to_test_container']=container['Id'] in cgroup
                item['process_name']=(folder/'comm').read_text().strip()[:80]
            except (FileNotFoundError,ProcessLookupError,PermissionError):
                item['process_changed_during_read']=True
        processes.append(item)
    lines=[line.strip()[:250] for line in text.splitlines() if re.search(r'NPU ID|Process id|Process name|memory|Memory',line)]
    details.append(dict(device=device,query_exit_code=p.returncode,processes=processes,proc_mem_excerpt=lines[:18]))
print(json.dumps(dict(inspection_complete=True,read_only=True,container_started=False,npu_tests_run=False,
    observed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),original_receipt_status=receipt['status'],
    operator_correctness_passed=True,rank_cleanup=receipt['rank_statuses'],container_state='exited',container_pid=0,
    current_occupancy=occupancy,safe_to_use=report['safe_to_use'],process_details=details,
    original_receipt_modified=False),ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-mc2-post-occupancy', target_hosts=['141.62.19.63'])
