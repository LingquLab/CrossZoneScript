"""Keep the native profiling worker and the verified CPU-prestart protocol."""
import ast
from pathlib import Path

import bundle
import config

RUNTIME = config.ROOT + '/runtime'


def function_source(source, name):
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    return '\n'.join(source.splitlines()[node.lineno-1:node.end_lineno])


def files():
    here = Path(__file__).parent
    root = here.parent
    fast = root / 'podc_faststart_retry'
    candidate = root / 'podc_dataflag_compare'
    prestart = root / 'podc_m128_prestart'
    replace = bundle.replace
    prepared = bundle.files()
    output = {name: prepared[name] for name in ['constants.py', 'verify_server.py', 'cache_tools.py']}
    for name in ['occupancy.py', 'ownership_guard.py', 'failure_kind.py', 'measurement_finished.py', 'controller.py']:
        output[name] = (candidate / name).read_text()
    for name in ['native_profile.py', 'profile_analysis.py']:
        output[name] = (fast / name).read_text()
    output['gate.py'] = (prestart / 'gate.py').read_text()
    worker = (fast / 'worker.py').read_text()
    worker = 'from constants import COMMITS,ARTIFACTS\nimport traceback\n' + worker
    worker = replace(worker, "choices=['faststart']", "choices=['m128','faststart']")
    worker = replace(worker, "dispatch_enabled=args.mode!='mte-baseline'", "dispatch_enabled=args.branch=='faststart' and args.mode!='mte-baseline'")
    worker = replace(worker, "task=ROOT/args.branch", 'task=Path(ARTIFACTS[args.branch])')
    worker = replace(worker, "row['source_modified']=False;row['source_patch']=None", "row['source_modified']=False;row['source_patch']=None\n row.update(fused_launch_requested=False,megamoe_kernel_completed=False,fast_start_enabled=dispatch_enabled,fast_start_config=dict(pre_packets=8,send_cores=32,experts=1,chunks=1) if dispatch_enabled else None)\n assert row['commit']==COMMITS[args.branch]")
    worker = replace(worker, "def save():record_path.write_text(json.dumps(row,indent=2))", "def save():\n  temporary=record_path.with_suffix('.tmp');temporary.write_text(json.dumps(row,indent=2));temporary.replace(record_path)")
    worker = replace(worker, "       align()\n       if events:events[0].record()", "       align()\n       row.update(last_fused_operation=label,last_fused_backend=args.branch+'_urma' if urma else 'mte_reference',fused_launch_requested=True)\n       if not row.get('first_launch_marker_saved'):row['first_launch_marker_saved']=True;save()\n       if events:events[0].record()")
    worker = replace(worker, '     launches+=1;return y,dict(info)', "     if urma and not row['megamoe_kernel_completed']:torch.npu.synchronize();row['megamoe_kernel_completed']=True;save()\n     launches+=1;return y,dict(info)")
    worker = replace(worker, ' except Exception as exc:\n  row.update(', " except Exception as exc:\n  (output/('rank'+format(rank,'04d')+'-error.txt')).write_text(traceback.format_exc())\n  row.update(")
    worker = replace(worker, "if __name__=='__main__':raise SystemExit(main())", "if __name__=='__main__':\n from gate import wait\n wait(torch.npu,ROOT,args.run_id)\n raise SystemExit(main())")
    output['worker.py'] = worker
    launch = (fast / 'launch.py').read_text()
    launch = 'from constants import ARTIFACTS\n' + launch
    launch = replace(launch, "task=ROOT/branch", 'task=Path(ARTIFACTS[branch])')
    launch = replace(launch, '  began=time.monotonic()\n', '  began=time.monotonic();released=False\n')
    launch = replace(launch, 'if time.monotonic()-began>=600:stop();code=124;break', "start=output/('node'+node+'-start.json')\n   if start.is_file() and not released:began=time.monotonic();released=True\n   if time.monotonic()-began>=(600 if released else 2600):stop();code=124;break")
    output['launch.py'] = launch
    lease = (prestart / 'lease.py').read_text()
    lease = replace(lease, "assert (branch, bs, mode) == ('m128', '256', 'baseline')", "assert branch in ('m128','faststart') and bs in ('256','512','1024') and mode in ('baseline','profile')\n    assert mode!='profile' or branch=='faststart'")
    lease = replace(lease, 'def monitor(proc, run, node, namespace):', 'def monitor(proc, run, node, namespace, branch, bs):')
    lease = replace(lease, "finished(data['rows'], node, 'm128', 256)", "finished(data['rows'], node, branch, int(bs))")
    lease = replace(lease, 'monitor(proc, run, node, namespace)', 'monitor(proc, run, node, namespace, branch, bs)')
    output['lease.py'] = lease
    controller = replace(output['controller.py'], "abort=folder/('abort-node'+str(NODE_VALUE)+'.json')", "abort=folder/'abort-request.json'")
    old_profile = function_source((fast / 'controller.py').read_text(), 'summarize')
    profile_clause = old_profile[old_profile.index(" if mode=='profile':"):old_profile.rindex(' return r')]
    extra = ''' if mode=='profile':
  assert branch=='faststart' and all(row['timer'] and row['profile']['timer_protocol']==11 and row['trace_events']>0 and row['trace_zip_sha256'] for row in rows)
  critical=max(rows,key=lambda row:row['durations_us'][-1])
  details=critical['native_details']
  r['native_reference_details']={key:details[key] for key in ['origin','metadata_columns','metadata_by_core','fast_by_core','combine_window','blind_spots']}
  r['observed_fast_packets_final_round']=sum(int(item[5]) for row in rows for item in row['native_fixed_rounds'][-1]['fast'])
  assert r['observed_fast_packets_final_round']>0,'Fast-start was enabled but no native fast packets were observed'
 r['fast_start_enabled']=branch=='faststart'
 r['default_fast_start']=dict(pre_packets=8,send_cores=32,experts=1,chunks=1) if branch=='faststart' else None
'''
    original_summary = function_source(controller, 'summarize')
    strict_summary = replace(original_summary, ' return r', profile_clause + extra + ' return r')
    output['controller.py'] = controller.replace(original_summary, strict_summary, 1)
    output['prestart_protocol.py'] = (prestart / 'run_server.py').read_text().split('\ndef main():', 1)[0]
    output['run_server.py'] = (here / 'run_server.py').read_text()
    for name, source in output.items():
        ast.parse(source, filename=name)
    for name in list(output):
        output[name] = output[name].replace('256,512,1024','32,64,128').replace('256, 512, 1024','32, 64, 128').replace("('256','512','1024')","('32','64','128')")
    output['prestart_protocol.py'] = output['prestart_protocol.py'].replace('WAIT_SECONDS = 1800','WAIT_SECONDS = 300').replace('within 1800 seconds','within 300 seconds')
    import sys
    sys.path.insert(0,str(root))
    from profile_rank0_policy import apply
    return apply(output)
