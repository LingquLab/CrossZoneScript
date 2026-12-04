import pathlib,json,subprocess,datetime
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');paths=[]
for parent in [pathlib.Path('/root/tilexr-build-validation'),pathlib.Path('/root/deepep-build-validation'),pathlib.Path('/root')]:
 if not parent.exists():continue
 for p in parent.iterdir():
  if p.is_dir() and ('tilexr' in p.name.lower() or 'dispatch' in p.name.lower() or 'ubx' in p.name.lower()):paths.append(str(p))
ms=[]
for p in [R/'tools/profiler/bin/msprof',R/'bin/msprof',pathlib.Path('/usr/local/Ascend/cann/tools/profiler/bin/msprof')]:
 if p.exists():
  q=subprocess.run([str(p),'--help'],capture_output=True,text=True,timeout=25);text=q.stdout+q.stderr;ms.append({'path':str(p),'real':str(p.resolve()),'exit':q.returncode,'relevant_help':[x[:220] for x in text.splitlines() if any(t in x.lower() for t in ['application','task-time','output=','runtime-api','ascendcl','child'])][:14]})
result={'sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'candidate_roots':sorted(set(paths))[:35],'profilers':ms,'compiler_version':(R/'compiler/version.info').read_text()[:250],'read_only':True,'no_kernel_or_hccl_or_ipc_call':True}
D=pathlib.Path('/root/deepep-build-validation/tilexr-ep16-same-input-preparation-v1');D.mkdir(exist_ok=True);(D/'inventory.json').write_text(json.dumps(result,indent=2));t=json.dumps(result,separators=(',',':'));assert len(t.encode())<3900;print(t)
