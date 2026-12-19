"""Fresh, bounded checks of .61/.62 before reusing the verified baseline."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import time
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness
import combine_ep16_perf_preflight as profiler
from combine_pod3_57_62_preflight import INSPECT
from combine_pod3_61_62_config import HOSTS,REVISION,SESSION,PORTS,SDK_SHA256,PREFLIGHT_FILE

def probe(host):
    device=readiness.probe(host)
    inventory=runner.remote_program(host,'host='+repr(host)+'\nrevision='+repr(REVISION)+'\n'+INSPECT,
                                    'CZD_POD3_INVENTORY ',70)
    code=profiler.PROBE.replace('29823',str(PORTS[1])).replace(
        '.combine-ep16-msprof-help.txt','.combine-ep16-msprof-help-79d46ef6.txt')
    tool=runner.remote_program(host,'host='+repr(host)+'\n'+code,'CZD_EP16_PERF_PREFLIGHT ',85)
    ready=(device.get('cann',{}).get('compiler') is True
           and device.get('rootinfo',{}).get('valid') is True
           and device.get('bootstrap_port_free') is True
           and device.get('sdk',{}).get('headers') is True
           and device.get('sdk',{}).get('library') is True
           and device.get('sdk',{}).get('sha256')==SDK_SHA256
           and len(device.get('health',[]))==8
           and all(item.get('query_ok') and item.get('health')==['OK'] for item in device.get('health',[]))
           and inventory.get('source_verified') is True
           and inventory.get('device_models')==['Ascend950DT']
           and inventory.get('arch')=='aarch64'
           and inventory.get('free_disk_gib',0)>2
           and all(inventory.get('ports',{}).get(str(port)) is True for port in PORTS)
           and len(inventory.get('artifacts',{}))==2
           and all(item.get('matches_baseline') for item in inventory.get('artifacts',{}).values())
           and tool.get('ready') is True
           and all(tool.get('profiler_options',{}).get(flag) is True
                   for flag in ['--task-time','--ai-core','--export','--output']))
    return {'host':host,'ready':ready,'readiness':device,'inventory':inventory,'profiler':tool}

def main():
    deploy.HOSTS=HOSTS
    readiness.PROBE=readiness.PROBE.replace('29819',str(PORTS[0]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(probe,HOSTS))
    ready=all(item['ready'] for item in hosts)
    result={'status':'PASS' if ready else 'BLOCKED','ready':ready,'hosts':hosts,
            'session':SESSION,'source_commit':REVISION,'checked_at_unix':time.time(),
            'master_addr':HOSTS[0],'correctness_port':PORTS[0],'profile_port':PORTS[1],
            'npu_launched':False}
    result['occupancy_gate_required']=True
    result['all_idle_at_preflight']=all(item['readiness'].get('occupancy')=='idle' for item in hosts)
    Path(PREFLIGHT_FILE).write_text(json.dumps(result,indent=2),encoding='utf-8')
    output=result if ready else {'status':'BLOCKED','phase':'environment_preflight',
                                'hosts':[{'host':item['host'],'ready':item['ready']} for item in hosts],
                                'evidence_file':PREFLIGHT_FILE,'npu_launched':False}
    print(json.dumps(output,sort_keys=True),file=sys.stdout if ready else sys.stderr)
    return 0 if ready else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
