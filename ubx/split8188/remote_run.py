"""Compare each eight-card group alone with both groups communicating; retain verified cohorts."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys

root=Path('/root/ubx-split8-c49ed6792b23')
revision='c49ed6792b231c29361e8807b4ad0946f573d409'
experiment=root/'source/experiments/intra_server_forward'
sys.path.insert(0,str(experiment))
from split8 import GROUP_A,GROUP_B,summarize
hashes=json.loads((root/'build-hashes.json').read_text())
assert all(hashlib.sha256((root/'build'/name).read_bytes()).hexdigest()==value for name,value in hashes.items())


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
    raise RuntimeError('no available control/bootstrap ports')


result=dict(host='90.90.93.188',revision=revision,root=str(root),hashes=hashes,
            group_A=GROUP_A,group_B=GROUP_B,aiv_per_rank=1,slot_bytes=4096,tick_hz=1000000000,
            clock_synchronization=False,hccl_launched=False,warmup=10,measured=50,order=[],
            baseline_median_us={'A':[],'B':[]},baseline_p95_us={'A':[],'B':[]},
            concurrent_median_us={'A':[],'B':[]},concurrent_p95_us={'A':[],'B':[]},verified_rank_rounds=0)
orders=[('A','B','both'),('both','B','A'),('B','both','A')]
for repeat,modes in enumerate(orders,1):
    for mode in modes:
        output=root/'results'/('run'+str(repeat))/mode
        label='run'+str(repeat)+'-'+mode
        if not (output/'summary.json').is_file():
            for attempt in range(3):
                with (root/(label+'-cleanup'+str(attempt)+'.stdout.log')).open('wb') as out,(root/(label+'-cleanup'+str(attempt)+'.stderr.log')).open('wb') as err:
                    subprocess.run(['python3',str(root/'remote_cleanup.py'),str(root)],stdout=out,stderr=err,check=True,timeout=130)
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(probe,range(16)))
                if all(d['idle'] for d in devices):break
            assert all(d['idle'] for d in devices),'NPU occupied before '+label
            port=port_pair()
            command=['python3',str(experiment/'split8.py'),'--mode',mode,'--build',str(root/'build'),
                     '--output',str(output),'--port',str(port),'--tick-hz','1000000000']
            with (root/(label+'.stdout.log')).open('wb') as out,(root/(label+'.stderr.log')).open('wb') as err:
                subprocess.run(command,stdout=out,stderr=err,check=True,timeout=200)
            provenance=dict(revision=revision,hashes=hashes,mode=mode,repeat=repeat,idle_before=devices,port=port)
            (output/'provenance.json').write_text(json.dumps(provenance,indent=2))
        summary=summarize(output,mode)
        assert json.loads((output/'summary.json').read_text())==summary
        assert json.loads((output/'provenance.json').read_text())['hashes']==hashes
        physical=GROUP_A if mode=='A' else GROUP_B if mode=='B' else GROUP_A+GROUP_B
        for rank,device in enumerate(physical):
            assert re.search(r'rank '+str(rank)+'/'+str(len(physical))+r' running devId:\s*'+str(device)+r'(?:\s|$)',(output/('rank'+str(rank)+'.log')).read_text())
        prefix='concurrent' if mode=='both' else 'baseline'
        for group,s in summary['groups'].items():
            result[prefix+'_median_us'][group].append([round(c['slowest_rank_receive_us']['median'],4) for c in s['cases']])
            result[prefix+'_p95_us'][group].append([round(c['slowest_rank_receive_us']['p95'],4) for c in s['cases']])
        result['order'].append([repeat,mode]);result['verified_rank_rounds']+=summary['verified_rank_rounds']
assert result['verified_rank_rounds']==23040
(root/'verified-split8-results.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,separators=(',',':')))
