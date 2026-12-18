"""Bounded guardian for the explicitly allocated 64-card test slot; no NPU allocation."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def identity(pid,proc_root=Path('/proc')):
    if pid<=1:return None
    path=proc_root/str(pid)
    try:
        fields=(path/'stat').read_text().rsplit(')',1)[1].split()
        env=(path/'environ').read_bytes().split(b'\0')
        fds=[]
        for fd in (path/'fd').iterdir():
            try:fds.append(os.readlink(fd))
            except OSError:pass
        return dict(pid=pid,start_time=fields[19],name=(path/'comm').read_text().strip()[:80],env=env,
                    npu_fd=any(re.fullmatch(r'/dev/(?:davinci[0-7]|davinci_manager|devmm_svm|hisi_hdc)',f) for f in fds))
    except (OSError,ValueError,IndexError):return None


def is_owned(row,cfg):
    if row is None:return False
    return ('MEGAMOE_TEST_ROOT='+cfg['root']).encode() in row['env'] and any(
        value.startswith(('MEGAMOE_TEST_RUN_ID='+cfg['test_prefix']).encode()) for value in row['env'])


def eligible(expected,current,registered,cfg):
    return expected is not None and current is not None and expected['pid'] in registered and expected['pid']>1 and \
        current['start_time']==expected['start_time'] and current['npu_fd'] and not is_owned(current,cfg) and \
        current['pid']!=os.getpid()


def send_if_same(expected,registered,cfg,sig):
    handle=None
    try:
        if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'):handle=os.pidfd_open(expected['pid'])
        current=identity(expected['pid'])
        if not eligible(expected,current,registered,cfg):return False
        if handle is not None:signal.pidfd_send_signal(handle,sig)
        else:
            again=identity(expected['pid'])
            if not eligible(expected,again,registered,cfg):return False
            os.kill(expected['pid'],sig)
        return True
    except (ProcessLookupError,PermissionError):return False
    finally:
        if handle is not None:os.close(handle)


def query(device):
    try:
        p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
        if p.returncode:return dict(device=device,known=False,pids=[])
        ids=sorted({int(v) for v in re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)})
        return dict(device=device,known=bool(ids) or 'No process in device.' in p.stdout,pids=ids)
    except (OSError,subprocess.TimeoutExpired):return dict(device=device,known=False,pids=[])


def main():
    cfg=json.loads(Path(sys.argv[1]).read_text())
    assert cfg['exclusive_slot_authorized'] is True and cfg['devices']==list(range(8))
    assert cfg['host']=='7.248.102.'+str(57+cfg['node']) and cfg['node'] in range(8)
    assert cfg['test_prefix']=='small-bs-guarded-e5b6781b-20261218-' and cfg['root']=='/dev/shm/small-bs-clean-e5b6781b-node'+str(cfg['node'])
    base=Path(cfg['guard_dir']);base.mkdir(parents=True,exist_ok=True)
    stop=base/'stop';state=base/'state.json';events=base/'events.jsonl';pending={};counts={};stopping=False
    signal.signal(signal.SIGTERM,lambda *_:stop.touch())
    start=time.monotonic();deadline=start+5700
    own_start=Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19]
    def save(status,**values):
        row=dict(status=status,pid=os.getpid(),start_time=own_start,guard_run_id=cfg['guard_run_id'],node=cfg['node'],counts=counts,elapsed_seconds=round(time.monotonic()-start,2),**values)
        temporary=state.with_suffix('.partial');temporary.write_text(json.dumps(row));temporary.replace(state)
    def record(event,row,sent=None):
        counts[event]=counts.get(event,0)+1
        item=dict(epoch=time.time(),event=event,pid=row['pid'],start_time=row['start_time'],name=row['name'],signal_sent=sent)
        with events.open('a') as stream:stream.write(json.dumps(item)+'\n')
    save('RUNNING')
    try:
        while time.monotonic()<deadline and not stop.exists():
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(query,cfg['devices']))
            registered={pid for d in devices for pid in d['pids']}
            unknown=[]
            for pid in sorted(registered):
                row=identity(pid)
                if row is None:unknown.append(pid);continue
                if is_owned(row,cfg):continue
                if not row['npu_fd']:unknown.append(pid);continue
                key=(pid,row['start_time']);entry=pending.get(key)
                if entry is None:
                    if send_if_same(row,registered,cfg,signal.SIGTERM):
                        pending[key]=dict(first=time.monotonic(),killed=False);record('external_term',row,int(signal.SIGTERM))
                elif not entry['killed'] and time.monotonic()-entry['first']>=5:
                    if send_if_same(row,registered,cfg,signal.SIGKILL):entry['killed']=True;record('external_kill_after_grace',row,int(signal.SIGKILL))
            save('RUNNING',known_devices=sum(d['known'] for d in devices),registered_processes=len(registered),unknown_identity_count=len(unknown))
            for _ in range(10):
                if stop.exists():break
                time.sleep(.2)
    finally:save('STOPPED',deadline_reached=time.monotonic()>=deadline)


if __name__=='__main__':main()
