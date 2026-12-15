import re,subprocess,sys
from pathlib import Path
d=Path.cwd()/'k2-templates/runs/huabei3-32p-tilexr-perf'
p=d/'1/execution/script.py'
s=p.read_text(encoding='utf-8').replace('tilexr/install-off','tilexr-profile/install-on').replace('809cc885b77536cdf7e112280bb5798dcea14b0483b794606b79c9f1be600c1c','e68d2f95c0a7175a1fe3a25a854eb6241d89e0b05215db1fe72c3331a1fc70ef')
s=s[:s.index('args=[')]+'''opts=folder/"options.json"
mapping=prefix/"share/tilexr/profiling/tilexr_alltoall_urma_full.mapping.json"
freq=json.loads(mapping.read_text())["cycles_per_us"]
opts.write_text(json.dumps(dict(cycles_per_us=freq,clock_basis="installed mapping; compare raw cycles",max_workspace_bytes=67108864)))
prof=prefix/"share/tilexr-unitest/controller/profiling.py"
needle='    report = json.loads(report_path.read_text(encoding="utf-8"))'
content=prof.read_text()
if needle in content and "if not report_path.is_file():" not in content:
    prof.write_text(content.replace(needle,'    if not report_path.is_file() and variant == "urma_jetty_peers_full":'+chr(10)+'        return Path('+repr(str(mapping))+')'+chr(10)+needle,1))
'''+s[s.index('args=['):]
s=s[:s.index('"--mode","perf"')]+'''"--mode","single","--profiling","--profiling-tool","internal","--profiling-options-file",str(opts),'''+s[s.index('"--init-timeout"'):]
s=s[:s.index('metrics=[]')]+"""report=output/'result.json'
j=json.loads(report.read_text()) if report.exists() else {}
text=log.read_text(errors='replace')+str(j.get('error',''))
print(json.dumps(dict(exit=code,folder=folder.name,status=j.get('status'),operator=j.get('operator_result',{}).get('status'),validated=[sum(v['status']=='passed' for v in c['validate'].values()) for c in j.get('checkpoints',[])],release=sum(v['status']=='passed' for v in j.get('phases',{}).get('release',{}).values()),files=sorted(set(p.name for p in output.rglob('*') if p.suffix in ['.csv','.json'] and 'rank-' not in p.name))[:20],errors=[x for x in ['Traceback','mapping','missing','failed','invalid','timeout','unsupported','not found','unrecognized','profiling','error','internal'] if x in text.lower()])),flush=True)
"""+s[s.index("'''",s.index('metrics=[]')):]
q=p.with_name('internal.py')
compile(s,str(q),'exec')
q.write_text(s,encoding='utf-8')
a=d/'3/execution/script.py'
b=a.with_name('internal.py')
b.write_text(a.read_text(encoding='utf-8').replace('"script.py"','"internal.py"'),encoding='utf-8')
proc=subprocess.run([sys.executable,'-X','utf8',str(b)],capture_output=True,timeout=900)
print(proc.returncode)
for name,data in [('out',proc.stdout),('err',proc.stderr)]:
 (b.parent/('internal.'+name)).write_bytes(data)
 for line in data.decode(errors='ignore').splitlines():
  if re.search('password|secret|token|pem|credential|auth',line,re.I):continue
  if line.startswith('{') or re.match('^[A-Za-z]+Error',line):print(line[:950])
  elif 'line ' in line:print(re.findall('line [0-9]+',line))
