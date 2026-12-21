"""Run pinned C++ Q32 correction against validated original capture intervals."""
from connection import *
import hashlib,tarfile,io,base64,csv,statistics,uuid
source=Path(__file__).parent/'grouped_clock_skew.cpp'
assert hashlib.sha256(source.read_bytes()).hexdigest()=='8a21b5aa8a6653c0a473d27716a11c93c17cca27f1011146c0c0f940d0e4e8b6'
index=json.loads((evidence/'tight-skew-input-index.json').read_text());assert len(index)==4
stage=base+'/analysis-skew683-'+uuid.uuid4().hex[:8]
shared_output=shared+'/summary/skew683-tight'
package=io.BytesIO()
with tarfile.open(fileobj=package,mode='w:gz') as t:
 t.add(source,arcname='grouped_clock_skew.cpp')
 for item in index:t.add(item['input'],arcname=item['label']+'-'+str(item['ordinal'])+'.input')
p=cloud(0,'test ! -e '+stage+' && mkdir -p '+stage+' && tar xzf - -C '+stage,package.getvalue(),timeout=90)
assert p.returncode==0,'skew CPU stage failed'
active=json.loads((evidence/'mainbc27-on-build.json').read_text())
code=r'''
from pathlib import Path
import subprocess,json,base64,shutil
stage=Path(STAGE);shared=Path(SHARED);shared.mkdir(parents=True,exist_ok=True)
p=subprocess.run(['c++','-std=c++14','-I'+INCLUDE,str(stage/'grouped_clock_skew.cpp'),'-o',str(stage/'grouped_clock_skew')],capture_output=True,text=True,timeout=60)
assert p.returncode==0,p.stderr[-1200:]
rows=[]
for path in sorted(stage.glob('*.input')):
 p=subprocess.run([str(stage/'grouped_clock_skew')],input=path.read_bytes(),capture_output=True,timeout=30)
 assert p.returncode==0,p.stderr.decode(errors='replace')[-1200:]
 output=shared/(path.stem+'.csv')
 if output.exists():assert output.read_bytes()==p.stdout
 else:output.write_bytes(p.stdout)
 rows.append(dict(name=path.stem,csv=base64.b64encode(p.stdout).decode()))
print('__SKEW_CSV__'+json.dumps(rows))
'''.replace('STAGE',repr(stage)).replace('SHARED',repr(shared_output)).replace('INCLUDE',repr(active['source']+'/include'))
p=cloud(0,shlex.join(['python3','-c',code]),timeout=360)
(evidence/'tight-skew683-run.out').write_bytes(p.stdout);(evidence/'tight-skew683-run.err').write_bytes(p.stderr)
assert p.returncode==0,'skew CPU run failed'
outputs=json.loads(p.stdout.decode().rsplit('__SKEW_CSV__',1)[1]);assert len(outputs)==4
summaries=[]
def stats(v):
 s=sorted(v);return dict(n=len(s),min=s[0],median=statistics.median(s),p95=s[min(len(s)-1,int(.95*len(s)))],max=s[-1])
for output in outputs:
 item=next(i for i in index if i['label']+'-'+str(i['ordinal'])==output['name'])
 raw=base64.b64decode(output['csv']).decode();rows=list(csv.DictReader(io.StringIO(raw)))
 assert len(rows)==768 and {(int(r['rank']),int(r['group']),r['scope']) for r in rows}=={(r,g,s) for r in range(64) for g in range(4) for s in ['all','remote_primary','remote_secondary']}
 (Path(item['cap'])/'tight-skew683.csv').write_text(raw)
 retained=json.loads((Path(item['cap'])/'tight-physical-analysis.json').read_text())
 expected={(r['rank'],r['group'],r['scope']):r for r in retained['first_rows']}
 for row in rows:
  match=expected[int(row['rank']),int(row['group']),row['scope']]
  for field in ['count','target','first_begin_delta','first_end_delta','last_end_delta']:assert int(row[field])==match[field], 'Python correction differs from pinned C++'

 groups={}
 for group in range(4):
  scopes={}
  for scope in ['all','remote_primary','remote_secondary']:
   selected=[r for r in rows if int(r['group'])==group and r['scope']==scope]
   assert all(int(r['hz'])==10**9 and int(r['count'])>0 for r in selected)
   scopes[scope]=dict(first_begin_delta_us=stats([int(r['first_begin_delta'])/1000 for r in selected]),first_end_delta_us=stats([int(r['first_end_delta'])/1000 for r in selected]),last_end_delta_us=stats([int(r['last_end_delta'])/1000 for r in selected]))
  groups[str(group)]=scopes
 summary=dict(label=item['label'],ordinal=item['ordinal'],capture=item['capture'],skew_tool_sha='683decec47eddb8f1632155e78695743b6c7fa46',library_sha='bc27e50b6f83de0835d829d90563520881e6eb6c',analyzer_sha='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216',rows=768,groups=groups,shared_csv=shared_output+'/'+output['name']+'.csv',limitations='First begin/end bound the first doorbell call only; main integer Q32 correction is used, but fit/age and model quantization errors remain. Last_end is not network completion.')
 (Path(item['cap'])/'tight-skew683-summary.json').write_text(json.dumps(summary,indent=2));summaries.append(summary)
 compact=dict(label=item['label'],ordinal=item['ordinal'],capture=item['capture'],rows=768,groups={g:{scope:dict(first_bounds_median_us=[v['first_begin_delta_us']['median'],v['first_end_delta_us']['median']],first_bounds_max_us=[v['first_begin_delta_us']['max'],v['first_end_delta_us']['max']],last_end_max_us=v['last_end_delta_us']['max']) for scope,v in scopes.items()} for g,scopes in groups.items()},shared_csv=summary['shared_csv'])
 print(json.dumps(compact),flush=True)
(evidence/'tight-skew683-summary.json').write_text(json.dumps(summaries,indent=2))
