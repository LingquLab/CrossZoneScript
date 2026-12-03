import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,datetime,uuid
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid
R=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1/instr-int8-v1')
s=json.loads((R/'result.json').read_text());assert s['correctness_passed']
raw=next((R/'raw').rglob('trace.json'));obj=json.loads(raw.read_text());mapping=json.loads((R/'instruction-pc-map.json').read_text());base=int(mapping['pc_base'],16)
lookup={(x['pipe'],int(x['pc'],16)):x for x in mapping['instruction_groups']}
E=R/'auxiliary-perfetto';E.mkdir(exist_ok=True)
origin=min(float(x['ts']) for x in obj['traceEvents'] if x.get('ph')=='X');tracks={'VECTOR':1,'MTE2':2,'MTE3':3}
ev=[{'ph':'M','name':'thread_name','pid':1,'tid':tid,'args':{'name':name+' instruction records (NOT token completion)'}} for name,tid in tracks.items()]
for e in obj['traceEvents']:
 if e.get('ph')!='X' or e.get('tid') not in tracks:continue
 args=dict(e.get('args',{}));pc=int(args['pc_addr'],16)-base;info=lookup[e['tid'],pc]
 args.update(relative_pc=hex(pc),disassembly=info['instruction'],semantics='Native instruction record interval; token identity and completion unverified')
 ev.append({'ph':'X','name':e['name']+' @'+hex(pc),'pid':1,'tid':tracks[e['tid']],'ts':float(e['ts'])-origin,'dur':float(e['dur']),'args':args})
(E/'int8-instruction-records.perfetto.json').write_text(json.dumps({'displayTimeUnit':'us','traceEvents':ev},indent=2))
(E/'README.txt').write_text('AUXILIARY ONLY. Real hardware8->12 INT8 InstrTimeline,59ed,CANN9.3. This is NOT a per-token quant/send envelope. Native PC observations are incomplete:128 source send operations but73records at PC0x564; GM pointers/registers and token IDs absent. Native event dur is retained without claiming issue/completion semantics. No token grouping fabricated, no overlap/hidden-time inferred. Missing debug_line prevents automatic source mapping. Frequency fallback1650MHz and application replay perturbation remain. Open int8-instruction-records.perfetto.json in Perfetto; use PC/disassembly args as supporting evidence. New Q_BEGIN/Q_READY/SEND_SUBMIT trace has not been executed yet.\n')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
files=[p for p in R.rglob('*') if p.is_file()]
manifest={'sha':s['sha'],'devices':[8,12],'classification':'auxiliary instruction records, NOT per-token completion','files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in files]}
encoded=json.dumps(manifest,indent=2).encode();a=R.parent/('int8-instr-aux-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(a,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 info=tarfile.TarInfo('export-manifest.json');info.size=len(encoded);tar.addfile(info,io.BytesIO(encoded))
print(json.dumps({'archive':str(a),'sha256':digest(a),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'file_count':len(files)+1,'perfetto_events':len(ev),'native_events':len(obj['traceEvents'])}))
'''
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=100)
 pathlib.Path('int8-instr-aux-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-250:]
 pack=json.loads(p.stdout);a=pathlib.Path('int8-instr-aux-'+uuid.uuid4().hex[:10]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=150)
 assert p.returncode==0 and digest(a)==pack['sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test/pipe-timeline/per-token');parent.mkdir(parents=True,exist_ok=True)
 dest=parent/'int8-instr-59ed-8-12'
 if dest.exists():dest=parent/('int8-instr-59ed-8-12-'+uuid.uuid4().hex[:8])
 dest.mkdir();actual=pathlib.Path('\\\\?\\'+str(dest.resolve()))
 with tarfile.open(a,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts
   p=actual.joinpath(*rel.parts);p.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,p.open('xb') as out:shutil.copyfileobj(src,out,1048576)
 manifest=actual/'export-manifest.json';assert digest(manifest)==pack['manifest_sha256'];data=json.loads(manifest.read_text())
 total=manifest.stat().st_size
 for row in data['files']:
  p=actual.joinpath(*pathlib.PurePosixPath(row['path']).parts);assert p.stat().st_size==row['bytes'] and digest(p)==row['sha256'];total+=row['bytes']
 result={'status':'EXPORTED_VERIFIED','classification':data['classification'],'destination':str(dest),'file_count':pack['file_count'],'bytes':total,'sha256_verified':True,'native_events':pack['native_events'],'perfetto_events':pack['perfetto_events'],'perfetto_file':str(dest/'auxiliary-perfetto/int8-instruction-records.perfetto.json'),'npu_launch':False}
 pathlib.Path('int8-instr-aux-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
