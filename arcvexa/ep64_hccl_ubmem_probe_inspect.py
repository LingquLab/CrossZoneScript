"""只读取双卡探针保存状态与链接错误，不编译、不执行。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


inspector.REMOTE = 'STATUS_SOURCE=' + repr((Path(__file__).parent / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n' + r'''
import json,re,subprocess,sys
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
prior=json.loads((root/'run/scripts/ep64-hccl-ubmem-probe-result.json').read_text())
folder=Path(prior['folder'])
assert folder.parent==root/'.arcvexa/probes' and folder.name.startswith('hccl-ubmem-')
logs=[]
for path in [folder/'compile.log',*sorted(folder.glob('rank-*.log'))]:
    if not path.is_file():continue
    lines=path.read_text(errors='replace').splitlines()
    errors=[line[:360] for line in lines if re.search(r'error:|undefined reference|cannot find|not found|probe rank=',line) and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
    logs.append(dict(name=path.name,diagnostics=list(dict.fromkeys(errors))[:8]))
plog=[]
pids=prior.get('process_pids',[])
for pid in pids:
    files=[]
    excerpts=[]
    for base in (Path('/root/ascend/log/debug/plog'),Path('/root/ascend/log/run/plog')):
        if not base.is_dir():continue
        candidates=[p for p in base.glob('plog-'+str(pid)+'_*') if p.is_file()]
        for path in sorted(candidates,key=lambda p:p.stat().st_mtime,reverse=True)[:3]:
            with path.open('rb') as f:
                f.seek(max(0,path.stat().st_size-512*1024))
                lines=f.read(512*1024).decode(errors='replace').splitlines()
            files.append(path.name)
            for line in lines:
                if re.search(r'\[ERROR\]|DestroyOneChannel|HcclChannelDestroy|HcclCommDestroy.*success|ChannelCommDestroy.*success|CheckChannel.*fail',line) and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I):
                    excerpts.append(line[:420])
    plog.append(dict(pid=pid,process_still_present=(Path('/proc')/str(pid)).exists(),files_scanned=files,errors=list(dict.fromkeys(excerpts))[:8]))
current=None
busy_processes=[]
if prior['device_probe_started']:
    inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=12),environments=[dict(name='ubmem-inspect-local',ssh='local')])
    p=subprocess.run([sys.executable,'-B','-c',STATUS_SOURCE,'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    observed=json.loads(p.stdout)
    current=dict(exit_code=p.returncode,safe_to_use=p.returncode==0 and observed.get('safe_to_use') is True,
                 devices=[dict(id=d['id'],state=d['state']) for e in observed['environments'] for d in e['devices']])
    for device in current['devices']:
        if device['state']!='busy':continue
        detail=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device['id'])],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        assert len(detail.stdout)<=65536
        occupants=sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',detail.stdout.decode(errors='replace'))})
        rows=[]
        for pid in occupants[:16]:
            proc=Path('/proc')/str(pid)
            row=dict(pid=pid,host_process_present=proc.exists(),belongs_to_probe=None)
            try:
                command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
                row['belongs_to_probe']=str(folder/'probe') in command
                row['process_name']=(proc/'comm').read_text().strip()[:50]
            except (FileNotFoundError,ProcessLookupError,PermissionError):pass
            rows.append(row)
        busy_processes.append(dict(device=device['id'],query_exit_code=detail.returncode,processes=rows))
print(json.dumps(dict(inspection_complete=True,read_only=True,prior_status=prior['status'],failed_stage=prior.get('failed_stage'),
    device_probe_started=prior['device_probe_started'],ranks=prior['ranks'],logs=logs,after=prior.get('after'),current_occupancy=current,
    busy_processes=busy_processes,plog=plog,probe_restarted=False)))
'''


if __name__ == '__main__':
    inspector.main(prefix='ep64-hccl-ubmem-runtime-inspect', remote_timeout=100)
