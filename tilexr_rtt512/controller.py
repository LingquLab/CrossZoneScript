"""Gate, launch, bound and verify the standalone native MEM batch on the selected pair."""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
from pathlib import Path
import shlex
import subprocess
import time

config=__CONFIG__
root=Path('/dev/shm')/('tilexr-native-controller-'+config['name']);root.mkdir(exist_ok=False)

def call(index,action):
    node=config['nodes'][index]
    wrapper='import base64;exec(base64.b64decode('+repr(config['helper64'])+'))'
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
        'root@'+node['host'],'python3 -c '+shlex.quote(wrapper)+' '+str(index)+' '+action],
        capture_output=True,text=True,timeout=40)
    if p.returncode:raise RuntimeError('node %d action %s failed: %s'%(index,action,p.stderr[-250:]))
    return json.loads(p.stdout)

def pair(action):
    with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda i:call(i,action),[0,1]))

def save():
    p=root/'status.tmp';p.write_text(json.dumps(result));p.replace(root/'status.json')

result=dict(run_id=config['run_id'],revision=config['revision'],phase='WAITING_IDLE',npu_started=False,
            idle_required_seconds=5,selected=[n['host'] for n in config['nodes']])
started=False
try:
    assert all(r.get('ready') for r in pair('ready'))
    assert all(v=='free' for r in pair('ports') for v in r.values()),'Selected port is busy'
    deadline=time.monotonic()+300;idle_since=None
    while time.monotonic()<deadline:
        devices=pair('snapshot');result['latest_devices']=devices
        if all(r['idle'] and r['known'] for r in devices):
            if idle_since is None:idle_since=time.monotonic()
            if time.monotonic()-idle_since>=5:
                fresh=pair('snapshot');result['latest_devices']=fresh
                if all(r['idle'] and r['known'] for r in fresh):break
                idle_since=None
        else:idle_since=None
        save();time.sleep(1 if idle_since is not None else 5)
    else:
        result['phase']='WAITING_IDLE_WINDOW_ENDED';save();(root/'result.json').write_text(json.dumps(result))
        print(json.dumps(result));raise SystemExit(0)
    started=True;result['phase']='RUNNING';result['npu_started']=True
    result['launch']=pair('start');save();launch=time.monotonic()
    while time.monotonic()-launch<570:
        states=pair('status');result['states']=states
        if all(s.get('status')=='EXITED' for s in states):result['phase']='FINISHED';break
        if any(s.get('status') in ('EXITED','LAUNCH_FAILED','STATE_READ_FAILED') and s.get('exit')!=0 for s in states):
            result['phase']='WORKER_FAILED';break
        if any(s.get('status')=='NOT_STARTED' and not s.get('supervisor_alive') for s in states):
            result['phase']='SUPERVISOR_FAILED';break
        devices=pair('snapshot')
        if any(not r['known'] or r['foreign'] for r in devices):
            result['performance_contended']=True;result['latest_interference']=devices
        save();time.sleep(2)
    else:result['phase']='NPU_WINDOW_TIMEOUT'
except Exception as exc:
    result.update(phase='CONTROL_FAILED',error=str(exc)[:400])
finally:
    if started:
        try:result['cleanup']=pair('cleanup');result['states']=pair('harvest')
        except Exception as exc:result.update(phase='CLEANUP_OR_HARVEST_FAILED',error=str(exc)[:400])
        states=result.get('states',[])
        closed=[r for s in states for r in s.get('closed',[])]
        ready=[r for s in states for r in s.get('ready',[])]
        samples=[r for s in states for r in s.get('samples',[])]
        cases=[r for s in states for r in s.get('cases',[])]
        expected={(8,1),(12,1)}
        from statistics import median,mean
        grouped={key:[r for r in samples if (r['peer'],r['buffers'])==key] for key in expected}
        statistics_valid=all(len(rows)==20 and {r['sample'] for r in rows}==set(range(20)) and
            all(r.get('payload_and_guards') is True and r.get('bytes')==512 and len(r.get('ticks',[]))==2 and
                r['ticks']==sorted(r['ticks']) and r.get('iterations')==100 and abs(r['batch_total_us']-(r['ticks'][1]-r['ticks'][0])/1000)<0.0011 and abs(r['total_us']-r['batch_total_us']/100)<0.000011 for r in rows)
            for rows in grouped.values())
        statistics_valid=statistics_valid and all((c['peer'],c['buffers']) in grouped and abs(median(r['total_us'] for r in grouped[(c['peer'],c['buffers'])])-c['p50_us'])<0.0011 for c in cases)
        statistics_valid=statistics_valid and all(abs(mean(r['total_us'] for r in grouped[(c['peer'],c['buffers'])])-c['mean_us'])<0.0011 and abs(sorted(r['total_us'] for r in grouped[(c['peer'],c['buffers'])])[18]-c['p95_us'])<0.0011 for c in cases)
        addresses=[r for s in states for r in s.get('addresses',[])]
        sent=[r for r in addresses if r.get('stage')=='address_row']
        received=[r for r in addresses if r.get('stage')=='receiver_address_row']
        address_valid=(len(sent)==len(received)==2 and {r['peer'] for r in sent}=={8,12} and {r['rank'] for r in received}=={8,12}
          and len({r['source_begin'] for r in sent})==1
          and all(r['row']==0 and r['bytes']==512 and r['token']==0 and int(r['source_begin'],16)%512==0 and int(r['mapped_destination_begin'],16)%512==0 and int(r['source_end_exclusive'],16)-int(r['source_begin'],16)==512 and int(r['mapped_destination_end_exclusive'],16)-int(r['mapped_destination_begin'],16)==512 for r in sent)
          and all(r['row']==0 and r['bytes']==512 and int(r['local_destination_begin'],16)%512==0 and int(r['local_destination_end_exclusive'],16)-int(r['local_destination_begin'],16)==512 for r in received))
        statistics_valid=statistics_valid and address_valid and all(abs(mean(r['batch_total_us'] for r in grouped[(c['peer'],c['buffers'])])-c['mean_batch_us'])<0.0011 for c in cases)
        endpoints=[r for s in states for r in s.get('rtt_status',[])]
        expected_roles={(peer,role) for peer in (8,12) for role in (0,1)}
        endpoint_valid=(len(endpoints)==100 and all(r['completed']==100 and r['success']==1 and r['polls']>=100 and r['rank']==(0 if r['role']==0 else r['peer']) for r in endpoints)
          and all(len([r for r in endpoints if (r['peer'],r['role'])==key])==25 and {r['sample'] for r in endpoints if (r['peer'],r['role'])==key}==set(range(-5,20)) for key in expected_roles)
          and all(len({r['generation'] for r in endpoints if r['peer']==peer and r['sample']==sample})==1 for peer in (8,12) for sample in range(-5,20)))
        rtt_addresses=[r for r in addresses if r.get('stage')=='rtt_addresses']
        endpoint_valid=endpoint_valid and len(rtt_addresses)==4 and all(r['bytes']==r['reply_bytes']==512 and int(r['local_receive'],16)%512==0 and int(r['remote_destination'],16)%512==0 for r in rtt_addresses)
        statistics_valid=statistics_valid and endpoint_valid
        valid=(result['phase']=='FINISHED' and len(states)==2 and all(s.get('exit')==0 and not s.get('errors') for s in states)
          and statistics_valid and len(ready)==16 and {r['rank'] for r in ready}==set(range(16))
          and all(r.get('cycles_per_second')==1000000000 for r in ready)
          and len(closed)==16 and {r['rank'] for r in closed}==set(range(16))
          and all(r.get('status')=='PASS' and r.get('rounds')==50 for r in closed)
          and len(cases)==2 and {(r['peer'],r['buffers']) for r in cases}==expected
          and all(r.get('sender')==config.get('sender_rank',0) and r.get('bytes')==512 and r.get('samples')==20 and r.get('iterations')==100 and r.get('reply_bytes')==512 and r.get('timing_scope')=='request512_reply512_rtt' and 0<r['min_us']<=r['p50_us']<=r['max_us'] for r in cases)
          and all(states[0].get('sample_counts',{}).get(str(peer)+':'+str(buffers))==20 for peer,buffers in expected)
          and len(result.get('cleanup',[]))==2 and all(r['owned_remaining']==0 for r in result['cleanup']))
        result['status']='PASS' if valid else 'NOT_PASS'
        result['ranks_verified']=len(closed)
        result['address_alignment_verified']=address_valid
        result['addresses']=addresses
        result['packet_bytes']=512
        result['source_local_device']=0
        result['warmups_per_target']=5
        result['samples_per_target']=20
        result['iterations_per_kernel']=100
        result['reply_bytes']=512
        result['endpoint_handshakes_verified']=endpoint_valid
        result['round_trips_per_target_including_warmups']=2500
        result['measured_round_trips_per_target']=2000
        if valid:
            result['cases']=[]
            for c in cases:
                rows=grouped[(c['peer'],c['buffers'])]
                result['cases'].append(dict(c,verified_mean_batch_us=mean(r['batch_total_us'] for r in rows),verified_mean_per_copy_us=mean(r['batch_total_us']/100 for r in rows)))
        result.setdefault('performance_contended',False)
    save();(root/'result.json').write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k not in ('latest_devices','latest_interference','states')}
export['states']=[{k:s[k] for k in ('status','exit','errors','log_sha256') if k in s} for s in result.get('states',[])]
print(json.dumps(export))
