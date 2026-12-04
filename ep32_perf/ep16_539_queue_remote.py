import pathlib,json,subprocess,hashlib
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');R.mkdir(parents=True,exist_ok=True)
q=[]
for name in ['mxfp8-bidir-5401975a34ed-v1','mxfp8-bidir-bb50f8db4af3-static-v1']:
 p=pathlib.Path('/root/tilexr-build-validation')/name/'result.json';s=json.loads(p.read_text());q.append({'root':str(p.parent),'sha':s['sha'],'status':s['status'],'experiment_launched':s['experiment_launched'],'runs':[{'status':x.get('status'),'exit':x.get('exit'),'aiv_per_rank':x.get('aiv_per_rank')} for x in s.get('runs',[])]})
assert q[0]['status']=='STOPPED' and all(x['status']=='EXITED' for x in q[0]['runs']) and not q[1]['experiment_launched'],'Quant job may be active'
check=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1/check_npu_status.py');assert hashlib.sha256(check.read_bytes()).hexdigest()=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
env=R/'env_list.json';env.write_text(json.dumps({'version':1,'environments':[{'name':'EP16-2x8P-host81-all16','ssh':'local','devices':list(range(16))}]}));p=subprocess.run(['/usr/bin/python3',str(check),str(env)],capture_output=True,text=True,timeout=120);(R/'occupancy.json').write_text(p.stdout);(R/'occupancy.stderr').write_text(p.stderr);occ=json.loads(p.stdout)
l=subprocess.run(['npu-smi','info','-l'],capture_output=True,text=True,timeout=30);(R/'npu-list.stdout').write_text(l.stdout);(R/'npu-list.stderr').write_text(l.stderr)
old=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1/build-result.json');prev=json.loads(old.read_text());assert not prev['device_launch']
o={'status':'QUEUE_UPDATED_PREFLIGHT_RECORDED','revision':'5393d0d6fb832bf8a6d0f5b67b925baeb809610c','replaces_unstarted_revision':prev['revision'],'quant_receipts':q,'occupancy_exit':p.returncode,'safe_to_use_all16':occ.get('safe_to_use',False),'npu_list_exit':l.returncode,'npu_list':l.stdout[:1000],'old341_status':prev['status'],'old341_device_launch':prev['device_launch'],'new_device_launch':False};(R/'queue-preflight.json').write_text(json.dumps(o,indent=2));print(json.dumps(o,separators=(',',':')))
