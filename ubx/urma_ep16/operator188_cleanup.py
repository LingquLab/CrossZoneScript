"""在.188按本次占用快照清理用户NPU/NIC进程，保留全部测试证据。"""

CLEANUP = r'''import concurrent.futures,json,os,pathlib,re,signal,socket,subprocess,time
assert socket.gethostname()=='root-188'
nics={p.name for p in pathlib.Path('/sys/class/infiniband').iterdir()}
protected={'init','systemd','sshd','hccp_service.bin','aicpu_scheduler','tsd'}
def query():
    pids=set();unknown=[]
    def device(index):
        try:
            result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(index)],capture_output=True,text=True,timeout=10)
            found={int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',result.stdout,re.I)}
            known=result.returncode==0 and (found or re.search(r'NPU ID\s*:\s*'+str(index)+r'\b',result.stdout))
            return index,found,bool(known)
        except (OSError,subprocess.TimeoutExpired):return index,set(),False
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices=list(pool.map(device,range(16)))
    for index,found,known in devices:
        pids.update(found)
        if not known:unknown.append('npu'+str(index))
    nic_counts={}
    for kind in ('ctx','qp'):
        try:
            result=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=20)
            if result.returncode:raise ValueError('rdma query failed')
            owned=set()
            def collect(value,inherited=None):
                if isinstance(value,list):
                    for child in value:collect(child,inherited)
                elif isinstance(value,dict):
                    name=str(value.get('ifname',value.get('dev',inherited))).split('/')[0]
                    pid=int(value.get('pid',0))
                    if name in nics and pid>0:owned.add(pid)
                    for child in value.values():
                        if isinstance(child,(dict,list)):collect(child,name)
            collect(json.loads(result.stdout));pids.update(owned);nic_counts[kind]=len(owned)
        except (OSError,ValueError,subprocess.TimeoutExpired):unknown.append(kind)
    return pids,unknown,nic_counts

def identity(pid):
    if pid<=1 or pid==os.getpid():return None
    p=pathlib.Path('/proc')/str(pid)
    try:
        fields=(p/'stat').read_text().rsplit(') ',1)[1].split()
        return dict(pid=pid,starttime=fields[19],exe=str((p/'exe').resolve(strict=True)),
                    name=(p/'comm').read_text().strip(),state=fields[0])
    except (OSError,ValueError,IndexError):return None

def matches(row):
    current=identity(row['pid'])
    return current and current['state']!='Z' and all(current[key]==row[key] for key in ('starttime','exe','name'))

pids,unknown,counts=query();assert len(pids)<=128,'unexpected process count'
selected=[];skipped=[]
for pid in sorted(pids):
    row=identity(pid)
    if row is None:continue
    if pathlib.Path(row['exe']).name in protected or row['name'] in protected:
        skipped.append(pid);continue
    selected.append(row)
result=dict(host='root@90.90.93.188',term=[],kill=[],skipped=skipped,processes=selected,
            reboot=False,reset=False,evidence_deleted=False,initial_unknown=unknown)
for row in selected:
    if matches(row):
        try:os.kill(row['pid'],signal.SIGTERM);result['term'].append(row['pid'])
        except ProcessLookupError:pass
deadline=time.monotonic()+10
while time.monotonic()<deadline and any(matches(row) for row in selected):time.sleep(.25)
for row in selected:
    if matches(row):
        try:os.kill(row['pid'],signal.SIGKILL);result['kill'].append(row['pid'])
        except ProcessLookupError:pass
deadline=time.monotonic()+30
while True:
    remaining,unknown,counts=query()
    ready=not remaining and not unknown
    if ready or time.monotonic()>=deadline:break
    time.sleep(1)
result.update(ready=ready,remaining=sorted(remaining),unknown=unknown,nic_owner_counts=counts)
print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if ready else 10)
'''
