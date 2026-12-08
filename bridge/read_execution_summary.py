import argparse,json,pathlib,re
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True,type=pathlib.Path)
a=json.loads(p.parse_args().args_file.read_text())
task=a['task'];iteration=a['iteration']
assert re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',task) and isinstance(iteration,int) and iteration>0
root=pathlib.Path.cwd().resolve();assert root.name=='e261ef04-9bc3-44de-a6df-8f3a9f812bc9'
folder=root/'runs'/task/str(iteration)/'execution'
report={'task':task,'iteration':iteration,'saved_summaries':[],'errors':[]}
p=folder/'stdout.log'
if p.exists():
 for line in p.read_text(errors='replace').splitlines():
  try:
   obj=json.loads(line)
   if len(json.dumps(obj).encode())<18000:report['saved_summaries'].append(obj)
  except ValueError:pass
p=folder/'stderr.log'
if p.exists():
 text=p.read_text(errors='replace')[-6000:]
 report['errors']=[l[:450] for l in text.splitlines() if any(k in l.lower() for k in ('error','assert','traceback','failed','unavailable','busy'))][-10:]
print(json.dumps(report))
