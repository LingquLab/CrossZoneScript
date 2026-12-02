"""Measure eight cards: first two per four-card group, using fixed candidate CLI mappings."""
import os
import concurrent.futures
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

root=Path(sys.argv[1])
revision=sys.argv[2]
spec=importlib.util.spec_from_file_location('benchmark',root/'source/experiments/intra_server_forward/run.py')
benchmark=importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)
worker=root/'build/ubx_forward_worker'
kernel=root/'build/ubx_intra_server_forward.o'
hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (worker,kernel)}
physical=[0,1,4,5,8,9,12,13]


def probe(device):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    idle=p.returncode==0 and not re.search(r'Process id\s*:',p.stdout) and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
    return {'device':device,'idle':idle,'exit':p.returncode}


def port_pair():
    for port in range(19200,32000,100):
        held=[]
        try:
            for offset in (0,16):
                sock=socket.socket();held.append(sock);sock.bind(('127.0.0.1',port+offset))
            return port
        except OSError:
            continue
        finally:
            for sock in held:
                sock.close()
    raise RuntimeError('no free control/bootstrap ports')


def emit(world, repeat, summary, reused):
    cases=[{'tokens':c['tokens_per_peer'],'latency_us':c['slowest_rank_receive_us'],
            'rank_median_us':c['rank_median_receive_us'],'slot_GBps':c['aggregate_slot_GBps'],
            'payload_GBps':c['aggregate_payload_GBps']} for c in summary['cases']]
    print(json.dumps({'world':world,'repeat':repeat,'verified_rank_rounds':world*240,
                      'physical_devices':physical,'reused_completed':reused,'cases':cases}),flush=True)


with (root/'cleanup.stdout.log').open('wb') as out,(root/'cleanup.stderr.log').open('wb') as err:
    subprocess.run(['python3',str(root/'remote_cleanup.py'),str(root)],stdout=out,stderr=err,check=True,timeout=130)

for world in (8,):
    for repeat in range(1,4):
        output=root/'results'/('world'+str(world))/('run'+str(repeat))
        if (output/'summary.json').is_file():
            summary=benchmark.summarize(output,10,50,1000000000,world,physical)
            emit(world,repeat,summary,True)
            continue
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            devices=list(pool.map(probe,range(16)))
        assert all(d['idle'] for d in devices),'NPU occupancy before sweep cohort: '+json.dumps(devices)
        output.mkdir(parents=True,exist_ok=False)
        port=port_pair()
        provenance={'revision':revision,'hashes':hashes,'world':world,'aiv_per_rank':1,'tick_hz':1000000000,
                    'physical_devices':physical,'clock_synchronization':False,'warmup':10,'measured':50,'devices':devices,'port':port}
        (output/'provenance.json').write_text(json.dumps(provenance,indent=2))
        processes=[]
        with benchmark.Server(('127.0.0.1',port),benchmark.Handler) as server:
            server.gate=benchmark.Gate(str(port),nodes=world)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for rank in range(world):
                    command=[str(worker),str(rank),str(port),str(kernel),str(output/('rank'+str(rank)+'.jsonl')),'10','50',str(world),str(physical[rank])]
                    with (output/('rank'+str(rank)+'.log')).open('wb') as log:
                        processes.append(subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT))
                deadline=time.monotonic()+180
                while any(p.poll() is None for p in processes):
                    assert all(p.returncode in (None,0) for p in processes),'rank worker failed'
                    assert time.monotonic()<deadline,'cohort timed out'
                    time.sleep(0.1)
                assert all(p.returncode==0 for p in processes),'rank worker failed'
            finally:
                server.gate.abort('controller finished')
                for p in processes:
                    if p.poll() is None:p.terminate()
                for p in processes:
                    try:p.wait(timeout=5)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                server.shutdown();thread.join()
        summary=benchmark.summarize(output,10,50,1000000000,world,physical)
        (output/'summary.json').write_text(json.dumps(summary,indent=2))
        emit(world,repeat,summary,False)

medians=[];p95=[]
for repeat in range(1,4):
    folder=root/'results/world8'/('run'+str(repeat))
    summary=benchmark.summarize(folder,10,50,1000000000,8,physical)
    for rank,device in enumerate(physical):
        assert re.search(r'rank '+str(rank)+r'/8 running devId:\s*'+str(device)+r'(?:\s|$)',(folder/('rank'+str(rank)+'.log')).read_text())
    medians.append([round(c['slowest_rank_receive_us']['median'],4) for c in summary['cases']])
    p95.append([round(c['slowest_rank_receive_us']['p95'],4) for c in summary['cases']])
result={'host':'90.90.93.188','revision':revision,'root':str(root),'physical_devices':physical,
        'median_us':medians,'p95_us':p95,'verified_rank_rounds':5760,'hashes':hashes,
        'aiv_per_rank':1,'warmup':10,'measured':50,'tick_hz':1000000000,'clock_synchronization':False}
(root/'verified-firsttwo-results.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,separators=(',',':')))
