"""EP64 admission, worker supervision, cleanup and Perfetto export."""
import argparse
import json
from pathlib import Path
import re
import sys
from check_pod import REMOTE_PROBE_SOURCE
from prepare import jump, HERE


def program(args):
    cfg={k:args[k] for k in ['sha','manifest','root','run','port']}
    assert re.fullmatch('[0-9a-f]{40}',cfg['sha'])
    assert re.fullmatch('[0-9a-f]{64}',cfg['manifest'])
    assert re.fullmatch('/dev/shm/dispatch-3a04090e-'+cfg['sha'][:9]+'-[a-z0-9-]{1,20}',cfg['root'])
    assert re.fullmatch('dispatch-3a04090e-[a-z0-9-]{1,24}',cfg['run'])
    cfg['idle_seconds']=args.get('idle_seconds',5)
    assert cfg['idle_seconds'] in (5,25)
    cfg['port']=args['master_port']
    assert 49000<=cfg['port']<=49999
    scripts={name:(HERE/(('' if name=='occupancy' else 'fused_')+name+'.py')).read_text(encoding='utf-8') for name in ['worker','occupancy','harvest']}
    scripts['worker']='PRELOAD='+repr((HERE/'fused_preload.py').read_text(encoding='utf8'))+'\n'+scripts['worker']
    return REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0] + (
        'cfg='+repr(cfg)+'\nscripts='+repr(scripts)+'\n'+(HERE/'fused_controller.py').read_text(encoding='utf-8'))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    before=jump(args,REMOTE_PROBE_SOURCE,80)
    assert len(before['nodes'])==8 and all(n['identity_verified'] for n in before['nodes'])
    report=jump(args,program(args),1600)
    ok=report['state'] in ['PASS','WAITING_IDLE_WINDOW_ENDED']
    if report['state']=='PASS':
        assert len(report['traces'])==8 and report['owned_remaining']==[0]*8
    print(json.dumps(report,separators=(',',':')),file=sys.stdout if ok else sys.stderr)
    if report['state']=='PASS' and args.get('export_trace'):
        import runpy
        runpy.run_path(str(HERE/'fused_export.py'),run_name='__main__')
    sys.exit(0 if ok else 1)
