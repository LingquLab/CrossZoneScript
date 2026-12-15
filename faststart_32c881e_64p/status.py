"""Bounded, read-only saved-state and build-process check; never relaunch work."""
import json
import common

PROBE = r'''from datetime import datetime,timezone
import json,pathlib
root=pathlib.Path(ROOT_VALUE)
result=dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),task_root_exists=root.exists(),files={},branches=[],active_processes=[])
for name in ['build-state.json','offline-state.json','once.json','benchmark-state.json']:
 p=root/name
 if p.is_file():
  d=json.loads(p.read_text())
  result['files'][name]={k:d.get(k) for k in ['stage','pass_','commits','completed_bs','error_type','error'] if k in d}
  if name=='benchmark-state.json':
   a=d.get('active_case',{});result['active_case']={k:a.get(k) for k in ['run_id','branch','bs','mode','stage','cpu_ready_rank_count','resource_poll_count','run_signal_at_utc','test_started','error_type','error','classification'] if k in a}
   result['cases']=[{k:c.get(k) for k in ['branch','commit','bs','mode','metrics','run_id']} for c in d.get('cases',[])]
for branch in ['m128','faststart']:
 task=root/branch;row=dict(branch=branch,source_exists=(task/'snapshot/source-manifest.json').is_file(),native_extensions=len(list((task/'snapshot/deep_gemm').glob('_C*.so'))),committed_cache_entries=len(list((task/'jit/cache').glob('*/.committed'))))
 p=task/'snapshot/source-manifest.json'
 if p.is_file():row['commit']=json.loads(p.read_text()).get('commit')
 p=root/(branch+'-prepare-result.json')
 if p.is_file():
  d=json.loads(p.read_text());row['saved_result']={k:d.get(k) for k in ['stage','pass_','seconds','error_type','error','first_errors','cache_entries','native_sha256'] if k in d}
 logs=[p for p in [task/'host-build.log',*sorted((task/'jit').glob('offline-*/build.log'))] if p.is_file()]
 if logs:
  p=max(logs,key=lambda p:p.stat().st_mtime);row['latest_log']=str(p);row['latest_log_bytes']=p.stat().st_size;row['latest_log_mtime_utc']=datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()
 result['branches'].append(row)
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0));entry=pathlib.Path(args[0]).name if args else ''
  if str(root/'build/build_server.py') in args or str(root/'runtime/campaign_server.py') in args or (entry in ['bisheng','ld.lld','g++','aarch64-target-linux-gnu-g++'] and any(str(root) in a for a in args)):
   result['active_processes'].append(dict(pid=int(p.name),entry=entry))
 except OSError:pass
print(json.dumps(result))
'''


def source():
    host = ('import subprocess\np=subprocess.run('+repr(['docker','exec','-i','deepep_test','python3','-B','-'])
        +',input='+repr(PROBE.replace('ROOT_VALUE',repr(common.ROOT)))
        +',capture_output=True,text=True,timeout=25)\nassert p.returncode==0,p.stderr[-1200:]\nprint(p.stdout)')
    return ('import json,pathlib,subprocess\nroot=pathlib.Path('+repr(common.ROOT)+')\n'
        +"result=dict(files={})\nfor n in ['build-state.json','offline-state.json','once.json','benchmark-state.json']:\n p=root/n\n if p.is_file():\n  d=json.loads(p.read_text());result['files'][n]={k:d[k] for k in ['stage','pass_','commits','completed_bs','error_type','error','nodes'] if k in d}\n"
        +'p=subprocess.run('+repr(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.61','python3 -B -'])
        +',input='+repr(host)+',capture_output=True,text=True,timeout=40)\n'
        +"if p.returncode==0:result['build_host']=json.loads(p.stdout)\nelse:result.update(query_failed=True,error=p.stderr[-1600:])\nprint(json.dumps(result))")


if __name__ == '__main__':
    result = dict(read_only=True,test_relaunched=False,device_status_queried=False,pc_saved={})
    for n in ['offline-state.json','build-state.json','benchmark-result.json','reconnect-recovery-proof.json']:
        p=common.WORK/n
        if p.is_file():
            d=json.loads(p.read_text(encoding='utf-8'))
            result['pc_saved'][n]={k:d[k] for k in ['stage','pass_','commits','branches','error_type','error','prior_pc_prepare_processes','task_root_exists'] if k in d}
    result['saved_remote'] = common.jump(source(), 60)
    common.save('current-state.json',result)
    payload=json.dumps(result);assert len(payload.encode())<45000
    print(payload)
