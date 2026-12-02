"""Run a bounded slice of DLPHY fanin pairs, preserving checked cohorts for resumable collection."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

root=Path('/root/ubx-fanin-2de658b73a4b')
revision='2de658b73a4bc321778b112542d68efafa4f1da8'
start,stop=map(int,sys.argv[1:3])
assert 0<=start<stop<=16
sys.path.insert(0,str(root/'source/experiments/intra_server_forward'))
from fanin import configurations,summarize
from run import Gate,Handler,Server

configs=configurations()
hashes=json.loads((root/'build-hashes.json').read_text())
assert all(hashlib.sha256((root/'build'/name).read_bytes()).hexdigest()==value for name,value in hashes.items())
(root/'configurations.json').write_text(json.dumps(configs,indent=2))


def probe(device):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    return dict(device=device,idle=p.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout)) and 'No process in device' in p.stdout)


def port_pair():
    for port in range(19400,32000,100):
        held=[]
        try:
            for offset in (0,16):
                sock=socket.socket();held.append(sock);sock.bind(('127.0.0.1',port+offset))
            return port
        except OSError:
            continue
        finally:
            for sock in held:sock.close()
    raise RuntimeError('no available ports')


def run(config,repeat):
    label='pair'+str(config['pair_index'])+'-'+config['variant']+'-run'+str(repeat)
    output=root/'results'/label
    if not (output/'summary.json').is_file():
        with (root/(label+'-cleanup.stdout.log')).open('wb') as out,(root/(label+'-cleanup.stderr.log')).open('wb') as err:
            subprocess.run(['python3',str(root/'remote_cleanup.py'),str(root)],stdout=out,stderr=err,check=True,timeout=130)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:idle=list(pool.map(probe,range(16)))
        assert all(d['idle'] for d in idle),'NPU occupied before '+label
        output.mkdir(parents=True,exist_ok=False)
        port=port_pair();processes=[]
        provenance=dict(revision=revision,hashes=hashes,configuration=config,repeat=repeat,idle_before=idle,port=port,
                        burst_rounds=64,tick_hz=1000000000,clock_synchronization=False)
        (output/'provenance.json').write_text(json.dumps(provenance,indent=2))
        with Server(('127.0.0.1',port),Handler) as server:
            server.gate=Gate(str(port),nodes=6)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for rank,device in enumerate(config['devices']):
                    command=[str(root/'build/ubx_fanin_worker'),str(rank),str(port),str(root/'build/ubx_intra_server_fanin.o'),str(output/('rank'+str(rank)+'.jsonl')),'10','50',str(device)]
                    with (output/('rank'+str(rank)+'.log')).open('wb') as log:
                        processes.append(subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT))
                deadline=time.monotonic()+180
                while any(p.poll() is None for p in processes):
                    assert all(p.returncode in (None,0) for p in processes),'rank worker failed: '+label
                    assert time.monotonic()<deadline,'cohort timed out: '+label
                    time.sleep(.1)
                assert all(p.returncode==0 for p in processes),'rank worker failed: '+label
            finally:
                server.gate.abort('cohort finished')
                for p in processes:
                    if p.poll() is None:p.terminate()
                for p in processes:
                    try:p.wait(timeout=5)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                server.shutdown();thread.join()
        summary=summarize(output,config)
        (output/'summary.json').write_text(json.dumps(summary,indent=2))
    summary=summarize(output,config)
    assert json.loads((output/'summary.json').read_text())==summary
    provenance=json.loads((output/'provenance.json').read_text())
    assert provenance['hashes']==hashes and provenance['configuration']==config
    for rank,device in enumerate(config['devices']):
        assert re.search(r'rank '+str(rank)+r'/6 running devId:\s*'+str(device)+r'(?:\s|$)',(output/('rank'+str(rank)+'.log')).read_text())
    return summary


result=dict(host='90.90.93.188',revision=revision,root=str(root),hashes=hashes,hccl_launched=False,pairs=[],verified_rank_bursts=0)
for index in range(start,stop):
    summaries={'A':[],'B':[]}
    for repeat in range(1,4):
        for variant in (('A','B') if repeat%2 else ('B','A')):
            config=configs[index*2+(variant=='B')]
            summary=run(config,repeat)
            summaries[variant].append(summary)
            result['verified_rank_bursts']+=summary['verified_rank_bursts']
    pair=dict(index=index,kind=configs[index*2]['kind'],pair=configs[index*2]['pair'],A=configs[index*2]['devices'],B=configs[index*2+1]['devices'])
    for variant in ('A','B'):
        pair[variant+'_burst_median_us']=[[round(c['receiver_burst_us']['median'],4) for c in s['cases']] for s in summaries[variant]]
        pair[variant+'_burst_p95_us']=[[round(c['receiver_burst_us']['p95'],4) for c in s['cases']] for s in summaries[variant]]
    result['pairs'].append(pair)
assert result['verified_rank_bursts']==(stop-start)*6*6*240
(root/('verified-pairs-'+str(start)+'-'+str(stop)+'.json')).write_text(json.dumps(result,indent=2))
print(json.dumps(result,separators=(',',':')))
