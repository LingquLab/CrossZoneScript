"""Release verified resource holders using pidfd when available, or immediate PID/start/executable revalidation on this host."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json,os,re,signal,socket,subprocess,sys,time

TASK=sys.argv[1]
assert re.fullmatch(r'[A-Za-z0-9_.-]{1,180}',TASK)
JOURNAL=Path('/root')/(TASK+'.json')
assert socket.gethostname()=='root-79' and os.geteuid()==0
assert not JOURNAL.exists(),'cleanup receipt exists; inspect saved effects, do not replay'
NICS={'hrn5_'+str(i) for i in range(8)}

def command(args,timeout=6):
    r=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    assert r.returncode==0,'resource query failed: '+args[0]
    return r.stdout

def npu(device):
    text=command(['npu-smi','info','-t','proc-mem','-i',str(device)],4)
    pids=sorted({int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',text,re.I)})
    assert re.search(rf'NPU ID\s*:\s*{device}\b',text) and (pids or 'No process in device' in text),'unknown NPU occupancy'
    return {'device':device,'pids':pids}

def identity(pid):
    try:
        p=Path('/proc')/str(pid);text=(p/'stat').read_text();parts=text.rsplit(') ',1)[1].split()
        if parts[0]=='Z':return None
        return {'pid':pid,'name':text.split(' (',1)[1].rsplit(') ',1)[0],'start_ticks':parts[19],
                'executable':str((p/'exe').resolve(strict=True)),'ppid':int(parts[1])}
    except FileNotFoundError:return None

def rdma(kind):
    data=json.loads(command(['rdma','-j','resource','show',kind]));owners=set();count=0
    def walk(value,device=None):
        nonlocal count
        if isinstance(value,list):
            for v in value:walk(v,device)
        elif isinstance(value,dict):
            device=value.get('ifname',value.get('dev',device))
            if device in NICS and 'pid' in value:
                pid=int(value['pid'])
                if pid>0:owners.add(pid);count+=1
            for v in value.values():
                if isinstance(v,(list,dict)):walk(v,device)
    walk(data)
    return kind,owners,count

def handles():
    # All eight hrn5 ports are in scope; map each uverbs character device first.
    names=set()
    for p in Path('/sys/class/infiniband_verbs').glob('uverbs*'):
        try:device=(p/'ibdev').read_text().strip()
        except OSError:
            ports=p/'device/infiniband'
            device=next((x.name for x in ports.iterdir() if x.name in NICS),None) if ports.is_dir() else None
        if device in NICS:names.add(p.name)
    assert len(names)==8,'cannot map all requested NIC character devices'
    owners={};deadline=time.monotonic()+8
    for p in Path('/proc').iterdir():
        assert time.monotonic()<deadline,'device-handle scan incomplete'
        if not p.name.isdecimal():continue
        found=set()
        try:
            for fd in (p/'fd').iterdir():
                assert time.monotonic()<deadline,'device-handle scan incomplete'
                try:target=os.readlink(fd)
                except FileNotFoundError:continue
                if target.startswith('/dev/infiniband/') and Path(target).name in names:found.add(Path(target).name)
        except FileNotFoundError:continue
        if found:owners[int(p.name)]=sorted(found)
    return owners

def snapshot():
    with ThreadPoolExecutor(max_workers=8) as pool:cards=list(pool.map(npu,range(16)))
    with ThreadPoolExecutor(max_workers=4) as pool:resources=list(pool.map(rdma,('qp','cq','mr','ctx')))
    opened=handles();pids=set(opened)
    for card in cards:pids.update(card['pids'])
    for _,owners,_ in resources:pids.update(owners)
    live={pid:info for pid in sorted(pids) if (info:=identity(pid)) is not None}
    return {'npu_busy':[row for row in cards if row['pids']],
            'resource_owner_entries':{kind:count for kind,_,count in resources},
            'device_handles':opened,'processes':live}

state={'host':'root@90.90.93.79','boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
       'authorization':'user requested NPU and NIC occupancy cleanup before BS512 test',
       'phase':'checking','npu_work_launched':False,'configuration_changed':False,'signals':[]}
def save():
    temporary=JOURNAL.with_suffix('.tmp');temporary.write_text(json.dumps(state));temporary.replace(JOURNAL)
def compact(s):
    return {'npu_busy':s['npu_busy'],'resource_owner_entries':s['resource_owner_entries'],
            'handle_holder_count':len(s['device_handles']),
            'processes':[{k:v for k,v in row.items() if k!='executable'}|{'executable_basename':Path(row['executable']).name}
                         for row in list(s['processes'].values())[:24]],'process_count':len(s['processes'])}
try:
    state['before']=snapshot()
    targets={pid:row for pid,row in state['before']['processes'].items() if pid in set(range(56809,56817))}
    assert all(Path(row['executable']).name=='reduce_scatter_test' for row in targets.values()),'PID identity differs; no signals sent'
    assert set(state['before']['processes'])<=set(targets),'new or unrelated holders detected; no signals sent'
    # Never signal the query itself, its SSH/session ancestors, or a system service.
    protected={1,os.getpid()};parent=os.getppid()
    while parent>1:
        protected.add(parent);p=identity(parent)
        if p is None:break
        parent=p['ppid']
    assert not protected.intersection(targets),'query ancestor reported as resource holder; stop'
    assert len(targets)<=64,'unexpected number of holders; retain evidence without broad cleanup'
    assert not any(Path(row['executable']).name in ('systemd','sshd','sshd-session') for row in targets.values()),'system service holds resource; stop'
    state['phase']='prepared';save()
    fresh=snapshot()
    for pid,expected in targets.items():
        current=identity(pid)
        if current is None:continue
        assert (current['start_ticks'],current['executable'])==(expected['start_ticks'],expected['executable']),'PID identity changed; stop'
    def send(pid,number):
        current=identity(pid)
        if current is None:return
        expected=targets[pid]
        assert (current['start_ticks'],current['executable'])==(expected['start_ticks'],expected['executable']),'PID identity changed; stop'
        transport='pidfd' if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal') else 'verified_pid'
        try:
            if transport=='pidfd':
                fd=os.pidfd_open(pid)
                try:
                    again=identity(pid)
                    if again is None:return
                    assert (again['start_ticks'],again['executable'])==(expected['start_ticks'],expected['executable']),'process changed while opening pidfd'
                    signal.pidfd_send_signal(fd,number)
                finally:os.close(fd)
            else:
                # Server79 Python lacks pidfd APIs. Re-read the live identity immediately
                # before the exact signal; never signal a reused PID or any new holder.
                again=identity(pid)
                if again is None:return
                assert (again['start_ticks'],again['executable'])==(expected['start_ticks'],expected['executable']),'PID identity changed before signal; stop'
                os.kill(pid,number)
        except ProcessLookupError:return
        state['signals'].append({'pid':pid,'signal':signal.Signals(number).name,'transport':transport});save()
    for pid in targets:
        if pid in fresh['processes']:send(pid,signal.SIGTERM)
    deadline=time.monotonic()+5
    while any(identity(pid) is not None for pid in targets) and time.monotonic()<deadline:time.sleep(.2)
    remaining=snapshot()
    for pid in targets:
        if pid in remaining['processes']:send(pid,signal.SIGKILL)
    state['phase']='verifying';save()
    final=None
    for attempt in range(3):
        time.sleep(.3);final=snapshot()
        if not final['npu_busy'] and not final['processes'] and not final['device_handles']:break
    state['after']=final
    assert not final['npu_busy'] and not final['processes'] and not final['device_handles'],'resource holders remain or a new workload arrived; test not launched'
    ports=[]
    for nic in sorted(NICS):
        p=Path('/sys/class/infiniband')/nic/'ports/1';link=(p/'state').read_text().strip()
        assert link.startswith('4:'),'NIC not ACTIVE'
        ports.append({'nic':nic,'state':link,'rate':(p/'rate').read_text().strip()})
    state.update(phase='complete',ready=True,nic_ports=ports);save()
    output={k:v for k,v in state.items() if k not in ('before','after')}
    output.update(before=compact(state['before']),after=compact(state['after']),
                  scope='live NPU process and user RDMA resource ownership; kernel resources retained; no exclusive reservation')
    text=json.dumps(output,separators=(',',':'),ensure_ascii=True);assert len(text.encode())<11000
    print(text)
except Exception as error:
    state.update(phase='failed',ready=False,error=type(error).__name__+': '+str(error)[:300]);save()
    print(json.dumps({k:v for k,v in state.items() if k not in ('before','after')}|{'before':compact(state['before']) if 'before' in state else None},separators=(',',':')))
    raise SystemExit(10)
