"""Run one four-card URMA exchange case with clock alignment and round barriers."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

ROOT=Path('/root/ubx-urma-bandwidth-397a33d9c9fe')
DEPS=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')


def objects(node,key):
    if isinstance(node,dict):
        if key in node: yield node
        for child in node.values(): yield from objects(child,key)
    elif isinstance(node,list):
        for child in node: yield from objects(child,key)


def rootinfo(mode):
    generated=ROOT/'hccl_rootinfo.json'
    if not generated.is_file():
        with (ROOT/'rootinfo-generator.log').open('wb') as log:
            result=subprocess.run(['mindcluster-tools','rootinfo','--output',str(generated)],stdout=log,stderr=subprocess.STDOUT,timeout=90)
        assert result.returncode==0 and generated.is_file(), 'RootInfo generation failed'
    data=json.loads(generated.read_bytes())
    # 保留 UDMA EID 的次序，过滤生成器同时输出的 MAC，按实验路由选择唯一端口归属。
    def clean(node):
        if isinstance(node,list):
            node[:]=[v for v in node if not(isinstance(v,dict) and isinstance(v.get('addr'),str) and len(v['addr'])==12)]
            for child in node: clean(child)
        elif isinstance(node,dict):
            for child in node.values(): clean(child)
    clean(data)
    for device in objects(data,'device_id'):
        entries=list(objects(device,'addr'))
        assert entries and all(re.fullmatch('[a-fA-F0-9]{32}',e['addr']) for e in entries)
        singles={e['ports'][0] for e in entries if len(e['ports'])==1}
        if mode=='within_4p':
            for entry in entries:
                if len(entry['ports'])>1: entry['ports']=[p for p in entry['ports'] if p not in singles]
        else:
            aggregate=[e for e in entries if len(e['ports'])==4]
            assert len(aggregate)==1, 'missing switched four-port EID'
            ports=set(aggregate[0]['ports'])
            for entry in entries:
                if len(entry['ports'])==1 and entry['ports'][0] in ports: entry['ports']=[]
        ports=[p for e in entries for p in e['ports']]
        assert len(ports)==len(set(ports)), 'duplicate EID port ownership'
    path=ROOT/(mode+'-rootinfo.json')
    path.write_text(json.dumps(data))
    return path


def occupants(device):
    probe=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
    assert probe.returncode==0 and re.search(rf'NPU ID\s*:\s*{device}\b',probe.stdout), 'unknown NPU occupancy'
    pids={int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',probe.stdout,re.I)}
    assert pids or 'No process in device' in probe.stdout, 'unknown NPU process output'
    return pids


def release(devices):
    counts={'term_sent':0,'kill_sent':0}
    def identity(pid):
        try: return (Path('/proc')/str(pid)/'stat').read_text().rsplit(') ',1)[1].split()[19]
        except FileNotFoundError: return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        for attempt in range(6):
            pids=set().union(*pool.map(occupants,devices))
            if not pids: return counts
            for pid in pids:
                assert pid>1 and pid not in (os.getpid(),os.getppid())
                original=identity(pid)
                if original is None: continue
                sig,key=(signal.SIGTERM,'term_sent') if attempt<2 else (signal.SIGKILL,'kill_sent')
                if identity(pid)==original:
                    try: os.kill(pid,sig); counts[key]+=1
                    except ProcessLookupError: pass
            time.sleep(3)
        assert not set().union(*pool.map(occupants,devices)), 'NPU occupation persists'
    return counts


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=('within_4p','same_zone_across_4p'))
    parser.add_argument('attempt',type=int)
    args=parser.parse_args()
    assert (ROOT/'build-status.txt').read_text().strip()=='complete 0'
    devices=(0,1,2,3) if args.mode=='within_4p' else (0,4,8,12)
    out=ROOT/(args.mode+'-tokens32-'+str(args.attempt))
    assert not out.exists(), 'prior test evidence exists'
    out.mkdir()
    os.environ['TILEXR_UDMA_ROOTINFO_PATH']=str(rootinfo(args.mode))
    os.environ['UBX_EP16_URMA_QP_ROUTE']='topology' if args.mode=='within_4p' else 'port_count:4'
    cleanup=release(devices)
    (out/'cleanup.json').write_text(json.dumps(cleanup))
    sys.path.insert(0,str(ROOT/'source/dispatch/dispatch-release/tests/hardware'))
    import run_ep16_first_hop as runner
    from clock_calibration import calibrate_local
    for port in range(18000,45000,100):
        try:
            for offset in (0,20,80):
                with socket.socket() as sock: sock.bind(('127.0.0.1',port+offset))
        except OSError: continue
        break
    else: raise RuntimeError('no free test ports')
    config=argparse.Namespace(build=ROOT/'dispatch-build',clock_install=DEPS/'clock-install',devices=devices,port=port+80-208,output=out)
    calibrate_local(config)
    # 校准完成后检查占用，避免已有进程影响正式测试。
    cleanup_after=release(devices)
    config.exchange=True
    config.urma=True
    config.forwarders=36
    config.warmup=10
    config.measured=50
    config.tick_hz=1000000000
    summary=runner.run_case(config,out/'case',args.mode,devices,32,port,config.clock_models)
    assert summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
    trace=out/'case/first-hop.last.trace.json'
    assert trace.is_file()
    summary.update(revision='397a33d9c9febb875ccd9aa53b86aed6c6c56618',cleanup=cleanup,cleanup_after_calibration=cleanup_after,trace=str(trace),trace_sha256=hashlib.sha256(trace.read_bytes()).hexdigest())
    (out/'receipt.json').write_text(json.dumps(summary))
    print(json.dumps(summary))

if __name__=='__main__': main()
